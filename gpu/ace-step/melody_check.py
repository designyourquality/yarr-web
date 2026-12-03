"""멜로디 · 박자 이상 검사 (2026-12-04 · 1차는 '기록만')

대표님: "가끔 멜로디가 엉뚱할 때가 있는데 걸러낼 수 있을까?"
소리 파형만으로 '조가 흔들림' · '박자가 무너짐' 을 숫자로 재요. 처음에는 경고(warns)로만 남기고
(곡을 버리지 않아요), 며칠 모아 귀로 '이상했던 곡' 과 맞춰 본 뒤 기준을 정해 사고(faults)로 올려요.

  key_off    곡 앞 75%(마지막 후렴 키 올림은 빼고)를 10초씩 잘라 조를 재서, 곡 전체 조와 '가깝지 않은' 조로
             들리는 구간 비율 (가까운 조 = 같은 조 · 나란한 장/단조 · 5도 위아래)
  key_conf   곡 전체 조가 얼마나 또렷한지 (Krumhansl 상관 · 낮으면 조가 흐릿 = 엉뚱하게 들리기 쉬움)
  tempo_dev  8초씩 잘라 잰 빠르기가 곡 전체 빠르기에서 4% 넘게 벗어난 구간 비율 (2배 · 절반은 같은 걸로 봐요)
  beat_gap   곡 중간(앞 10초 · 끝 15초 제외)에서 박이 사라진 가장 긴 구간 (초) · 드럼 빠진 브릿지도 걸릴 수 있어 경고만

numpy 만 써요 (GPU 이미지에 새로 깔 것 없음) · 곡당 1초 안팎
  사용: python melody_check.py <음원> [음원 ...]   → 곡마다 JSON 한 줄
"""
import json
import subprocess
import sys

import numpy as np

SR = 22050
KEY_OFF_WARN = 0.35      # 조가 멀리 들리는 구간 비율이 이보다 크면 경고
KEY_CONF_WARN = 0.50     # 곡 전체 조 상관이 이보다 낮으면 경고
TEMPO_DEV_WARN = 0.30    # 빠르기가 흔들리는 구간 비율
BEAT_GAP_WARN = 12.0     # 박이 사라진 구간 (초)

# Krumhansl-Kessler 조 프로필 (장조 · 단조)
_MAJ = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
_MIN = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
NAMES = 'C C# D D# E F F# G G# A A# B'.split()


def pcm(path: str) -> np.ndarray:
    r = subprocess.run(['ffmpeg', '-v', 'error', '-i', path, '-ac', '1', '-ar', str(SR), '-f', 'f32le', '-'],
                       capture_output=True, check=False)
    return np.frombuffer(r.stdout, dtype=np.float32)


def _stft_mag(x: np.ndarray, win: int, hop: int) -> np.ndarray:
    n = 1 + (len(x) - win) // hop
    if n <= 0:
        return np.zeros((0, win // 2 + 1), dtype=np.float32)
    idx = np.arange(win)[None, :] + hop * np.arange(n)[:, None]
    return np.abs(np.fft.rfft(x[idx] * np.hanning(win).astype(np.float32), axis=1)).astype(np.float32)


def chroma(x: np.ndarray, win: int = 8192, hop: int = 4096) -> tuple[np.ndarray, np.ndarray]:
    """프레임별 12음 세기 (80Hz~2kHz · 화음 · 멜로디 영역) · 프레임 크기(소리 큰 곳만 쓰려고)"""
    mag = _stft_mag(x, win, hop)
    f = np.fft.rfftfreq(win, 1 / SR)
    m = mag
    midi = np.full(len(f), -1)
    ok = f > 0
    midi[ok] = np.round(69 + 12 * np.log2(f[ok] / 440.0)).astype(int)
    c = np.zeros((mag.shape[0], 12), dtype=np.float32)
    for n in range(40, 85):                       # E2 ~ C#6 · 음 하나당 평균 (높은 음일수록 칸이 많아 쏠리지 않게)
        sel = midi == n
        if sel.any():
            c[:, n % 12] += m[:, sel].max(1)
    c = np.sqrt(c / (c.sum(1, keepdims=True) + 1e-9))   # 프레임마다 크기 맞춤 · 큰 음이 다 먹지 않게
    return c, mag.sum(1)


def key_of(c: np.ndarray) -> tuple[int, int, float]:
    """평균 12음 → (으뜸음 0~11, 0=장 1=단, 상관)"""
    v = c.mean(0) if c.ndim == 2 else c
    if not np.isfinite(v).all() or v.std() < 1e-9:
        return 0, 0, 0.0
    best = (0, 0, -2.0)
    for mode, prof in enumerate((_MAJ, _MIN)):
        for t in range(12):
            r = float(np.corrcoef(v, np.roll(prof, t))[0, 1])
            if r > best[2]:
                best = (t, mode, r)
    return best


def _sig(t: int, mode: int) -> int:
    """조표 위치 (5도권 0~11) · 나란한 단조는 장조와 같은 자리"""
    major = t if mode == 0 else (t + 3) % 12
    return (major * 7) % 12


def related(a: tuple[int, int], b: tuple[int, int]) -> bool:
    d = (_sig(*a) - _sig(*b)) % 12
    return d in (0, 1, 11)


def key_drift(x: np.ndarray) -> dict:
    c, loud = chroma(x)
    if len(c) < 40:
        return {}
    fps = SR / 4096
    cut = int(len(c) * 0.75)                       # 마지막 후렴 키 올림은 빼요
    keep = loud > np.percentile(loud[:cut], 30)    # 조용한 곳은 빼요
    body = c[:cut][keep[:cut]]
    t, mode, conf = key_of(body)
    win, hop = int(10 * fps), int(5 * fps)
    off = tot = 0
    for s in range(0, cut - win + 1, hop):
        seg = c[s:s + win][keep[s:s + win]]
        if len(seg) < win // 2:
            continue
        wt, wm, wr = key_of(seg)
        tot += 1
        if wr > 0.3 and not related((wt, wm), (t, mode)):
            off += 1
    return {'key': f"{NAMES[t]}{'m' if mode else ''}", 'key_conf': round(conf, 3),
            'key_off': round(off / tot, 3) if tot else 0.0}


def onset_env(x: np.ndarray, win: int = 1024, hop: int = 512) -> np.ndarray:
    """스펙트럼 증가량 (드럼 · 자음이 치는 순간) · 초당 약 43칸"""
    m = np.log1p(1000 * _stft_mag(x, win, hop))
    d = np.maximum(0, np.diff(m, axis=0)).sum(1)
    d = d - np.convolve(d, np.ones(16) / 16, mode='same')   # 느린 변화 빼기
    return np.maximum(0, d)


def _ac_tempo(e: np.ndarray, fps: float) -> tuple[float, float]:
    """자기상관으로 빠르기(BPM) · 박 또렷함(0~1)"""
    e = e - e.mean()
    if e.std() < 1e-9:
        return 0.0, 0.0
    ac = np.correlate(e, e, mode='full')[len(e) - 1:]
    ac = ac / (ac[0] + 1e-9)
    lo, hi = int(fps * 60 / 200), int(fps * 60 / 60)
    if hi >= len(ac):
        return 0.0, 0.0
    seg = ac[lo:hi]
    k = int(np.argmax(seg)) + lo
    return 60 * fps / k, float(max(0.0, ac[k]))


def _ratio_dev(a: float, b: float) -> float:
    if a <= 0 or b <= 0:
        return 1.0
    return min(abs(a * r / b - 1) for r in (0.5, 2 / 3, 1.0, 1.5, 2.0))


def beat(x: np.ndarray) -> dict:
    e = onset_env(x)
    fps = SR / 512
    if len(e) < fps * 30:
        return {}
    bpm, clar = _ac_tempo(e, fps)
    win, hop = int(8 * fps), int(4 * fps)
    devs, clars, starts = [], [], []
    for s in range(0, len(e) - win + 1, hop):
        b, cl = _ac_tempo(e[s:s + win], fps)
        clars.append(cl)
        devs.append(_ratio_dev(b, bpm))
        starts.append(s / fps)
    clars, devs, starts = np.array(clars), np.array(devs), np.array(starts)
    good = clars >= 0.25 * max(1e-6, np.median(clars))
    tempo_dev = float(np.mean(devs[good] > 0.04)) if good.any() else 0.0
    # 박이 사라진 가장 긴 구간 (앞 10초 · 끝 15초 제외)
    dur = len(e) / fps
    mid = (starts >= 10) & (starts + 8 <= dur - 15)
    weak = (clars < 0.35 * np.median(clars)) & mid
    longest = run = 0
    for w in weak:
        run = run + 1 if w else 0
        longest = max(longest, run)
    gap = 0.0 if longest == 0 else (longest - 1) * 4 + 8
    return {'bpm': round(bpm, 1), 'pulse': round(clar, 3), 'tempo_dev': round(tempo_dev, 3), 'beat_gap': float(gap)}


def check_pcm(x: np.ndarray) -> tuple[list[str], dict]:
    """quality_check 에서 불러요: (경고 목록, 측정값)"""
    m: dict = {}
    m.update(key_drift(x))
    m.update(beat(x))
    w = []
    if m.get('key_off', 0) > KEY_OFF_WARN:
        w.append('key_drift')
    if 0 < m.get('key_conf', 1) < KEY_CONF_WARN:
        w.append('key_blur')
    if m.get('tempo_dev', 0) > TEMPO_DEV_WARN:
        w.append('tempo_unstable')
    if m.get('beat_gap', 0) >= BEAT_GAP_WARN:
        w.append('beat_gap')
    return w, m


if __name__ == '__main__':
    for p in sys.argv[1:]:
        w, m = check_pcm(pcm(p))
        print(json.dumps({'file': p, 'warns': w, 'm': m}, ensure_ascii=False))
