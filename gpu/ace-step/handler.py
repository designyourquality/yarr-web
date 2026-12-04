"""YARR 보컬곡 GPU 서버 (RunPod Serverless) · ACE-Step 1.5 (MIT · 가사로 노래하는 공개 모델)

서버 함수(house-music)가 이렇게 불러요:
  POST https://api.runpod.ai/v2/<엔드포인트 id>/run
       {"input": {"caption": "korean trot, female vocal, ...", "lyrics": "[Verse]\\n...", "duration": 150,
                  "vocal_language": "ko", "bpm": 120, "seed": 123, "instrumental": false}}
  GET  https://api.runpod.ai/v2/<엔드포인트 id>/status/<id>  →  {"status": "COMPLETED", "output": {"audio_b64": "<mp3 base64>", ...}}
결과는 base64 mp3 로 돌려주고, 저장소에 올리는 건 서버 함수가 해요 (이 서버에는 Supabase 키를 두지 않아요).

커버(직접 찍기 실험): {"input": {..., "src_audio_b64": "<mp3/wav base64 · 8MB 이하>", "cover_strength": 0.55}}
  → ACE-Step 의 cover 작업: 가이드 음원의 멜로디 · 리듬 · 코드 구조를 따라 caption · lyrics 대로 새로 만들어요.
     cover_strength 1.0 = 구조를 꽉 따름 · 0.5 = 반반 · 0.2 = 느슨하게 (곡 길이는 가이드 길이를 따라요)
직접 찍기(앱): {"input": {..., "guide": {"bpm": 100, "key": "C", "chords": ["C","G","Am","F"],
                                        "notes": [{"beat": 0, "pitch": 0, "len": 1}, ...], "drums": true},
                         "cover_strength": 0.55}}
  → 이 서버가 음표 · 코드로 가이드 음원을 바로 합성해서(yarr_guide.py · numpy) 커버로 만들어요.
     보컬곡은 가이드 멜로디 소리를 30% 줄여요 (크면 가사 대신 '뚜루루' 로 따라 불러요 · 2026-11-01 실험)
음질 옵션 (실험 · 빠지면 지금과 똑같이):
  "dit": "acestep-v15-turbo" | "acestep-v15-turbo-shift3" | "acestep-v15-xl-turbo" (처음 쓰면 받아서 같은 작업자에 올려 둬요)
  "shift": 1.0~5.0 (공식 문서는 turbo 에 3.0 권장) · "steps": 4~20 (turbo 기본 8)
  "master": true → 마지막 mp3 변환 때 쇳소리 대역(3.5~6kHz) -2dB · 중저음(150~300Hz) +1.5dB · 가벼운 압축
  "guide_melody": "all" | "gaps" (gaps = 멜로디는 전주 · 간주에만, 노래 구간은 코드만) · "guide_lowpass": true (가이드 2kHz 위를 깎아 전자음 질감이 덜 옮게)

환경 변수 (RunPod → 엔드포인트)
  HF_TOKEN            Hugging Face 토큰 (Secret 으로 · 공개 모델이라 없어도 되지만 받기가 빨라요)
  ACE_DIT             기본 acestep-v15-turbo (8단계 · 빠름)
  ACE_LM              기본 acestep-5Hz-lm-1.7B (곡 구조 · 가사 정렬 담당)
  ACE_CKPT            모델을 둘 쓰기 가능한 폴더 (기본 /tmp/ace_ckpt)
  RUNPOD_HF_CACHE     RunPod 'Cached model' 위치 (기본 /runpod-volume/huggingface-cache/hub)
                      → Cached model 에 ACE-Step/Ace-Step1.5 를 넣으면 처음 켜질 때 다시 받지 않아요
  MAX_SECONDS         한 곡 최대 길이 (기본 240초) · MP3_KBPS 기본 192
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import tempfile
import time

MAX_SECONDS = int(os.environ.get('MAX_SECONDS', '240'))
MP3_KBPS = int(os.environ.get('MP3_KBPS', '192'))
DIT = os.environ.get('ACE_DIT', 'acestep-v15-turbo')
LM = os.environ.get('ACE_LM', 'acestep-5Hz-lm-1.7B')
CKPT = os.environ.get('ACE_CKPT', '/tmp/ace_ckpt')
RUNPOD_HF_CACHE = os.environ.get('RUNPOD_HF_CACHE', '/runpod-volume/huggingface-cache/hub')
# RunPod 'Model' 칸은 ACE-Music/Ace-Step1.5 (저장소 이름이 바뀜) · 예전 이름도 같이 찾아요 (2026-12-04)
MAIN_REPO_DIRS = ('models--ACE-Music--Ace-Step1.5', 'models--ACE-Step--Ace-Step1.5')
LANGS = {'ko', 'en', 'ja', 'zh', 'es', 'fr', 'de', 'pt', 'it', 'ru', 'unknown'}

_DIT = None
_LLM = None
_DITS: dict = {}
DIT_CHOICES = {'acestep-v15-turbo', 'acestep-v15-turbo-shift3', 'acestep-v15-xl-turbo',
               # 엔진 상위 버전 실험 (2026-11-20): sft 는 50단계 + CFG(guidance) · 공식 표 '품질 매우 높음(XL sft)'
               'acestep-v15-sft', 'acestep-v15-xl-sft'}
LM_CHOICES = {'acestep-5Hz-lm-1.7B', 'acestep-5Hz-lm-4B'}
_LMS: dict = {}
MASTER_AF = 'equalizer=f=4500:t=q:w=0.8:g=-2,equalizer=f=220:t=q:w=0.9:g=1.5,acompressor=threshold=-18dB:ratio=2:attack=20:release=250:makeup=1'


def shadow_cached_checkpoints() -> bool:
    """RunPod 가 미리 받아 둔 모델(읽기 전용)을 쓰기 가능한 폴더에 '그림자'로 만들어요.
    큰 가중치 파일은 링크만 걸고, ACE-Step 이 시작할 때 덮어쓰는 .py 파일만 복사해요 → 10GB 를 다시 받지 않아요."""
    snaps = next((p for p in (os.path.join(RUNPOD_HF_CACHE, d, 'snapshots') for d in MAIN_REPO_DIRS) if os.path.isdir(p)), None)
    if not snaps:
        return False
    revs = sorted(os.listdir(snaps))
    if not revs:
        return False
    src_root = os.path.join(snaps, revs[-1])
    for dirpath, _dirs, files in os.walk(src_root, followlinks=True):
        rel = os.path.relpath(dirpath, src_root)
        dst_dir = os.path.normpath(os.path.join(CKPT, rel))
        os.makedirs(dst_dir, exist_ok=True)
        for f in files:
            src, dst = os.path.join(dirpath, f), os.path.join(dst_dir, f)
            if os.path.lexists(dst):
                continue
            if f.endswith('.py') or f.endswith('.json'):
                shutil.copyfile(os.path.realpath(src), dst)   # 작은 파일: 복사 (덮어써도 되게)
            else:
                os.symlink(os.path.realpath(src), dst)        # 큰 가중치: 링크
    return True


def load_models():
    """처음 한 번만 불러요 (같은 작업자는 다음 요청부터 바로 만들어요)"""
    global _DIT, _LLM
    if _DIT is not None:
        return _DIT, _LLM
    os.makedirs(CKPT, exist_ok=True)
    os.environ['ACESTEP_CHECKPOINTS_DIR'] = CKPT
    if shadow_cached_checkpoints():
        print('미리 받아 둔 ACE-Step 모델 사용', flush=True)
    from acestep.handler import AceStepHandler
    from acestep.llm_inference import LLMHandler
    from acestep.model_downloader import ensure_lm_model, ensure_main_model

    token = os.environ.get('HF_TOKEN') or None
    ok, msg = ensure_main_model(checkpoints_dir=__import__('pathlib').Path(CKPT), token=token, prefer_source='huggingface')
    if not ok:
        raise RuntimeError(f'모델 받기 실패: {msg}')
    ok, msg = ensure_lm_model(LM, checkpoints_dir=__import__('pathlib').Path(CKPT), token=token, prefer_source='huggingface')
    if not ok:
        raise RuntimeError(f'LM 받기 실패: {msg}')

    dit = AceStepHandler()
    status, ok = dit.initialize_service(project_root=os.path.dirname(CKPT), config_path=DIT, device='cuda')
    if not ok:
        raise RuntimeError(f'DiT 준비 실패: {status}')
    llm = LLMHandler()
    status, ok = llm.initialize(checkpoint_dir=CKPT, lm_model_path=LM, backend='pt', device='cuda')
    if not ok:
        raise RuntimeError(f'LM 준비 실패: {status}')
    _DIT, _LLM = dit, llm
    _DITS[DIT] = dit
    return dit, llm


_ON_GPU: dict = {}


def _small_gpu() -> bool:
    """24GB 급(4090 등)이면 True · 48GB 이상은 모델을 모두 GPU 에 둬요"""
    import torch
    return torch.cuda.get_device_properties(0).total_memory < 40 * 1024 ** 3


def _move(h, dev: str) -> None:
    """한 엔진(DiT · 소리 변환기 · 글 이해 모델)을 통째로 GPU ↔ CPU 로 옮겨요 (다시 불러오는 것보다 훨씬 빨라요)"""
    for attr in ('model', 'vae', 'text_encoder'):
        m = getattr(h, attr, None)
        if m is not None and hasattr(m, 'to'):
            m.to(dev)
    if getattr(h, 'silence_latent', None) is not None:
        h.silence_latent = h.silence_latent.to(dev)


def _park_all(except_name: str | None = None) -> None:
    """24GB GPU: 지금 쓸 엔진 말고는 전부 CPU 로 (2026-11-20 메모리 실험: XL + 기본 엔진을 같이 올리면 편집 기능이 모두 메모리 부족)"""
    import gc
    import torch
    moved = False
    for k, h in _DITS.items():
        if k != except_name and _ON_GPU.get(k, True):
            _move(h, 'cpu')
            _ON_GPU[k] = False
            moved = True
    if moved:
        gc.collect()
        torch.cuda.empty_cache()


def get_dit(name: str | None):
    """요청마다 다른 DiT · 한 번 올린 모델은 같은 작업자에 남겨 둬요
    24GB GPU 는 '지금 쓰는 엔진 하나만 GPU' (나머지는 CPU 메모리에 대기 · 옮기는 데 몇 초)"""
    dit, _ = load_models()
    name = name if name and name != DIT else DIT
    small = _small_gpu()
    if name not in _DITS:
        if small:
            _park_all()
            for k in [k for k in _DITS if k != DIT]:   # 추가 엔진은 하나만 (CPU 메모리도 아껴요)
                del _DITS[k]
                _ON_GPU.pop(k, None)
        from acestep.handler import AceStepHandler
        from acestep.model_downloader import ensure_dit_model
        ok, msg = ensure_dit_model(name, checkpoints_dir=__import__('pathlib').Path(CKPT), token=os.environ.get('HF_TOKEN') or None, prefer_source='huggingface')
        if not ok:
            raise RuntimeError(f'{name} 받기 실패: {msg}')
        h = AceStepHandler()
        status, ok = h.initialize_service(project_root=os.path.dirname(CKPT), config_path=name, device='cuda')
        if not ok:
            raise RuntimeError(f'{name} 준비 실패: {status}')
        _DITS[name] = h
        _ON_GPU[name] = True
    h = _DITS[name]
    if small:
        _park_all(except_name=name)
        if not _ON_GPU.get(name, True):
            _move(h, 'cuda')
            _ON_GPU[name] = True
    return h


def _is_oom(e: Exception) -> bool:
    return 'out of memory' in str(e).lower()


def get_lm(name: str | None):
    """요청마다 다른 작곡 모델(LM) · 4B 는 공식 '작곡 · 멜로디 따라 하기 강함' (2026-11-20 실험용)
    24GB GPU 에서는 기본(1.7B) + 4B + XL 을 같이 올리면 모자라서 48GB 일 때만 받아요"""
    _, llm = load_models()
    if not name or name == LM:
        return llm
    if name in _LMS:
        return _LMS[name]
    import torch
    if torch.cuda.get_device_properties(0).total_memory < 40 * 1024 ** 3:
        raise RuntimeError('LAB_NEEDS_48GB: 큰 작곡 모델은 48GB 작업자에서만 돌려요')
    from acestep.llm_inference import LLMHandler
    from acestep.model_downloader import ensure_lm_model
    ok, msg = ensure_lm_model(name, checkpoints_dir=__import__('pathlib').Path(CKPT), token=os.environ.get('HF_TOKEN') or None, prefer_source='huggingface')
    if not ok:
        raise RuntimeError(f'{name} 받기 실패: {msg}')
    h = LLMHandler()
    status, ok = h.initialize(checkpoint_dir=CKPT, lm_model_path=name, backend='pt', device='cuda')
    if not ok:
        raise RuntimeError(f'{name} 준비 실패: {status}')
    _LMS[name] = h
    return h


def clean_input(inp: dict) -> dict:
    """요청 값 확인 (서버 함수가 조립한 값만 와요 · 그래도 한 번 더 막아요)"""
    if not isinstance(inp, dict):
        raise ValueError('input 이 없어요')
    caption = str(inp.get('caption') or inp.get('prompt') or '').strip()
    if not 3 <= len(caption) <= 600:
        raise ValueError('caption 은 3~600자')
    instrumental = bool(inp.get('instrumental'))
    lyrics = '' if instrumental else str(inp.get('lyrics') or '').strip()
    if not instrumental and not 5 <= len(lyrics) <= 3000:
        raise ValueError('lyrics 는 5~3000자 (연주곡이면 instrumental: true)')
    try:
        duration = int(round(float(inp.get('duration') or 150)))
    except (TypeError, ValueError):
        duration = 150
    duration = max(30, min(MAX_SECONDS, duration))
    lang = str(inp.get('vocal_language') or 'ko').strip().lower()
    lang = lang if lang in LANGS else 'unknown'
    bpm = inp.get('bpm')
    bpm = int(bpm) if isinstance(bpm, (int, float)) and 40 <= bpm <= 220 else None
    seed = inp.get('seed')
    seed = int(seed) if isinstance(seed, (int, float)) and seed >= 0 else -1
    src = inp.get('src_audio_b64')
    src_bytes = None
    if src:
        try:
            src_bytes = base64.b64decode(str(src), validate=False)
        except Exception as e:  # noqa: BLE001
            raise ValueError(f'src_audio_b64 를 읽지 못했어요: {e}')
        if not 1000 <= len(src_bytes) <= 8 * 1024 * 1024:
            raise ValueError('src_audio 는 1KB~8MB')
    guide = None
    if inp.get('guide') is not None and not src_bytes:
        import yarr_guide
        guide = yarr_guide.check(inp.get('guide'))
        x = yarr_guide.render(guide, duration, melody_gain=1.0 if instrumental else 0.7,
                              melody_where='gaps' if inp.get('guide_melody') == 'gaps' else 'all', lowpass=inp.get('guide_lowpass') is True)
        src_bytes = yarr_guide.to_wav_bytes(x)
    # 구간 다시 만들기 (2026-11-04): 원본 테이크(src_audio_b64)에서 repaint_start ~ repaint_end 초만 새로
    task = 'repaint' if inp.get('task') == 'repaint' else None
    rs, re_ = inp.get('repaint_start'), inp.get('repaint_end')
    if task:
        if not src_bytes:
            raise ValueError('repaint 에는 src_audio_b64 가 필요해요')
        if not all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in (rs, re_)) or not 0 <= rs < re_ or not 3 <= re_ - rs <= 90:
            raise ValueError('repaint 구간은 3~90초')
    strength = inp.get('cover_strength')
    strength = float(strength) if isinstance(strength, (int, float)) and 0.0 <= strength <= 1.0 else 0.55
    return {'caption': caption, 'lyrics': lyrics, 'instrumental': instrumental, 'duration': duration,
            'vocal_language': lang, 'bpm': bpm, 'seed': seed, 'src_bytes': src_bytes, 'cover_strength': strength,
            'guide': guide is not None,
            'task': task, 'repaint_start': float(rs) if task else None, 'repaint_end': float(re_) if task else None,
            'dit': str(inp['dit']) if inp.get('dit') in DIT_CHOICES else None,
            'shift': float(inp['shift']) if isinstance(inp.get('shift'), (int, float)) and 1.0 <= inp['shift'] <= 5.0 else None,
            # sft 계열은 50단계 (turbo 는 8) · 2026-11-20 상한 64
            'steps': int(inp['steps']) if isinstance(inp.get('steps'), (int, float)) and 4 <= inp['steps'] <= 64
            else (50 if str(inp.get('dit', '')).endswith('sft') else 8),
            'guidance': float(inp['guidance']) if isinstance(inp.get('guidance'), (int, float)) and 1.0 <= inp['guidance'] <= 15.0 else None,
            'lm': str(inp['lm']) if inp.get('lm') in LM_CHOICES else None,
            'master': inp.get('master') is True,
            # 내 반주에 노래 얹기 (2026-11-14): 커버로 노래를 만든 뒤 목소리만 뽑아 원래 반주 위에 얹어요
            'sing': inp.get('sing') is True and src_bytes is not None and not instrumental,
            # 보컬곡에 얹기 (2026-11-14): 원곡 목소리를 먼저 빼고(Demucs) 그 반주 위에 새 목소리 · 커버 가이드는 원곡 그대로(멜로디를 따라 불러요)
            'strip': inp.get('strip') is True,
            # 고음 점수 (2026-11-25 · 발라드 고음 곡): 'f' | 'm' 이 오면 목소리를 뽑아 꼭대기 음 · 버틴 시간 · 삑사리 · 음량을 재요
            'high': inp['high_score'] if inp.get('high_score') in ('f', 'm') and not instrumental else None,
            # 운영팀 곡만 (2026-11-20): Audiobox 완성도(CE) 참고 점수
            'aesthetics': inp.get('aesthetics') is True,
            # 조 고정 (실험 · 앞으로 직접 찍기 조 맞추기): 'C Major' · 'A Minor' · 'Am' 처럼 · 이상하면 무시
            'keyscale': str(inp['keyscale']) if isinstance(inp.get('keyscale'), str)
            and __import__('re').fullmatch(r'[A-G][#b]?(m| Major| Minor)?', inp['keyscale']) else ''}


# 음량 맞추기 (2026-11-12 · '이번 곡은 소리가 작다'): 만든 곡을 들려주기 전에 -14 LUFS 쪽으로 '음량만' 옮겨요.
# 압축 · 리미터 없이 볼륨만 바꿔서 곡의 강약(조용한 프리코러스 → 큰 마지막 후렴)은 그대로예요.
# 올려도 가장 큰 순간이 -1 dBTP 를 넘지 않을 만큼만 올리고, 너무 크게 바꾸지 않게 ±6 dB 안에서만 움직여요.
TARGET_LUFS, PEAK_CEIL = -14.0, -1.0


def loudness(path: str, af: str = '') -> tuple[float, float] | None:
    """(통합 음량 LUFS, 가장 큰 순간 dBTP) · 재지 못하면 None"""
    chain = (af + ',' if af else '') + 'ebur128=peak=true'
    r = subprocess.run(['ffmpeg', '-v', 'info', '-nostats', '-i', path, '-af', chain, '-f', 'null', '-'],
                       capture_output=True, text=True)
    tail = r.stderr[r.stderr.rfind('Summary:'):] if 'Summary:' in r.stderr else ''
    import re
    i = re.search(r'I:\s*(-?[\d.]+)\s*LUFS', tail)
    pk = re.search(r'Peak:\s*(-?[\d.]+|-inf)\s*dBFS', tail)
    if not i or not pk or pk.group(1) == '-inf':
        return None
    return float(i.group(1)), float(pk.group(1))


def level_gain(path: str, af: str = '') -> float:
    m = loudness(path, af)
    if not m or m[0] < -60:
        return 0.0
    g = min(TARGET_LUFS - m[0], PEAK_CEIL - m[1])
    g = max(-6.0, min(6.0, g))
    return round(g, 2) if abs(g) >= 0.3 else 0.0


def encode_mp3(path: str, kbps: int = MP3_KBPS, master: bool = False, level: bool = False) -> bytes:
    with tempfile.TemporaryDirectory() as tmp:
        mp3 = os.path.join(tmp, 'a.mp3')
        chain = MASTER_AF if master else ''
        g = 0.0
        if level:
            try:
                g = level_gain(path, chain)
            except Exception as e:   # noqa: BLE001 — 재지 못하면 그대로 내보내요
                print(f'level skip: {e!r}'[:200])
        if g:
            chain = (chain + ',' if chain else '') + f'volume={g}dB'
        af = ['-af', chain] if chain else []
        r = subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', path, *af, '-codec:a', 'libmp3lame', '-b:a', f'{kbps}k', mp3],
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f'mp3 변환 실패: {r.stderr[:200]}')
        with open(mp3, 'rb') as f:
            return f.read()


STEMS_PY = os.environ.get('STEMS_PY', '/opt/conda/bin/python')


def stems(inp: dict, t0: float) -> dict:
    """보컬 · 반주 나누기 (2026-11-04 · Demucs htdemucs · /opt/conda 파이썬에서 따로 돌려요 · ACE 패키지는 그대로)"""
    src = inp.get('src_audio_b64')
    data = base64.b64decode(str(src or ''), validate=False)
    if not 1000 <= len(data) <= 8 * 1024 * 1024:
        raise ValueError('src_audio 는 1KB~8MB')
    with tempfile.TemporaryDirectory() as tmp:
        src_path = os.path.join(tmp, 'in.wav' if data[:4] == b'RIFF' else 'in.mp3')
        with open(src_path, 'wb') as f:
            f.write(data)
        r = subprocess.run([STEMS_PY, '/app/yarr_stems.py', src_path, tmp], capture_output=True, text=True, timeout=600)
        if r.returncode != 0:
            raise RuntimeError(f'스템 나누기 실패: {(r.stderr or r.stdout)[-300:]}')
        out = {}
        for name in ('vocals', 'backing'):
            out[f'{name}_b64'] = base64.b64encode(encode_mp3(os.path.join(tmp, f'{name}.wav'), kbps=160)).decode('ascii')
    return {**out, 'format': 'mp3', 'took': round(time.time() - t0, 1), 'task': 'stems'}


def _src_file(inp: dict, tmp: str) -> str:
    data = base64.b64decode(str(inp.get('src_audio_b64') or ''), validate=False)
    if not 1000 <= len(data) <= 8 * 1024 * 1024:
        raise ValueError('src_audio 는 1KB~8MB')
    path = os.path.join(tmp, 'in.wav' if data[:4] == b'RIFF' else 'in.mp3')
    with open(path, 'wb') as f:
        f.write(data)
    return path


def align(inp: dict, t0: float) -> dict:
    """구간 찾기 (2026-11-07): 노래 줄이 나오는 시간 → 서버가 1절 · 후렴 버튼 시간을 맞춰요 (align.py · /opt/conda)"""
    # 2026-11-12: 'lines'(부르는 순서대로 가사 줄)를 주면 받아쓰기 대신 강제 정렬로 줄마다 [시작, 끝, 점수]를 돌려줘요
    lang = str(inp.get('vocal_language') or 'ko')
    lines = inp.get('lines') if isinstance(inp.get('lines'), list) else None
    with tempfile.TemporaryDirectory() as tmp:
        src = _src_file(inp, tmp)
        cmd = [VOCAL_PY, '/app/yarr_align.py', src, lang]
        if lines:
            lp = os.path.join(tmp, 'lines.json')
            with open(lp, 'w', encoding='utf-8') as f:
                json.dump([str(x)[:200] for x in lines[:300]], f, ensure_ascii=False)
            cmd.append(lp)
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=900)   # engine 4: 받아쓰기 두 번 (원곡 · 보컬)
        if r.returncode != 0 or not r.stdout.strip():
            raise RuntimeError(f'구간 찾기 실패: {(r.stderr or r.stdout)[-300:]}')
        res = json.loads(r.stdout.strip().splitlines()[-1])
    out = {'segments': res.get('segments') or [], 'took': round(time.time() - t0, 1), 'task': 'align'}
    if isinstance(res.get('lines'), list):
        out.update(lines=res['lines'], vocals=bool(res.get('vocals')))
        # 2026-11-13 engine 2: 가수가 건너뛴 줄은 [-1, -1, -1] (받아쓰기로 짝을 지어 찾아요)
        out.update({k: res[k] for k in ('engine', 'matched', 'wm_error', 'heard', 'whisper', 'vocal_heard_error') if k in res})
    elif res.get('fa_error'):
        out['fa_error'] = res['fa_error']
    return out


_RUBBER = None


def _has_rubberband() -> bool:
    global _RUBBER
    if _RUBBER is None:
        r = subprocess.run(['ffmpeg', '-v', 'error', '-filters'], capture_output=True, text=True)
        _RUBBER = 'rubberband' in (r.stdout or '')
    return _RUBBER


def _num(v, lo: float, hi: float, d: float = 0.0) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return d
    return d if x != x else min(hi, max(lo, x))


REVERB = {1: 'aecho=0.8:0.6:50|90:0.16|0.09', 2: 'aecho=0.8:0.7:70|130|190:0.26|0.16|0.09'}


def mix(inp: dict, t0: float) -> dict:
    """믹스 · 키 · 빠르기 (2026-11-07): 보컬/반주 크기(dB) · 보컬 울림 · 키(반음) · 빠르기(배)
    보컬/반주/울림을 안 바꾸면 Demucs 없이 키 · 빠르기만 바꿔요. 소리가 넘치지 않게 마지막에 리미터."""
    vdb, bdb = _num(inp.get('vocal_db'), -9, 6), _num(inp.get('backing_db'), -9, 6)
    rev = int(_num(inp.get('reverb'), 0, 2))
    pitch = int(round(_num(inp.get('pitch'), -3, 3)))
    tempo = round(_num(inp.get('tempo'), 0.9, 1.1, 1.0), 3)
    sr = 44100
    if pitch or abs(tempo - 1.0) > 0.001:
        ratio = 2 ** (pitch / 12)
        tail = (f'rubberband=pitch={ratio:.5f}:tempo={tempo}:formant=preserved' if _has_rubberband()
                else f'asetrate={sr}*{ratio:.5f},aresample={sr},atempo={tempo / ratio:.5f}')
    else:
        tail = 'anull'
    with tempfile.TemporaryDirectory() as tmp:
        src = _src_file(inp, tmp)
        out = os.path.join(tmp, 'mix.wav')
        if vdb or bdb or rev:
            r = subprocess.run([STEMS_PY, '/app/yarr_stems.py', src, tmp], capture_output=True, text=True, timeout=600)
            if r.returncode != 0:
                raise RuntimeError(f'스템 나누기 실패: {(r.stderr or r.stdout)[-300:]}')
            vf = f'volume={vdb}dB' + (f',{REVERB[rev]}' if rev else '')
            graph = (f'[0:a]aresample={sr},{vf}[v];[1:a]aresample={sr},volume={bdb}dB[b];'
                     f'[v][b]amix=inputs=2:normalize=0:duration=longest,{tail},alimiter=limit=0.97[o]')
            cmd = ['ffmpeg', '-v', 'error', '-y', '-i', os.path.join(tmp, 'vocals.wav'), '-i', os.path.join(tmp, 'backing.wav'),
                   '-filter_complex', graph, '-map', '[o]', out]
        else:
            cmd = ['ffmpeg', '-v', 'error', '-y', '-i', src, '-af', f'aresample={sr},{tail},alimiter=limit=0.97', out]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        if r.returncode != 0:
            raise RuntimeError(f'믹스 실패: {r.stderr[-300:]}')
        data = encode_mp3(out)
        d = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', out],
                           capture_output=True, text=True)
    seconds = round(_num((d.stdout or '').strip(), 0, 1000), 1)
    return {'audio_b64': base64.b64encode(data).decode('ascii'), 'format': 'mp3', 'seconds': seconds,
            'params': {'vocal_db': vdb, 'backing_db': bdb, 'reverb': rev, 'pitch': pitch, 'tempo': tempo},
            'rubberband': _has_rubberband(), 'took': round(time.time() - t0, 1), 'task': 'mix'}


def handler(job: dict) -> dict:
    t0 = time.time()
    if isinstance(job.get('input'), dict) and job['input'].get('task') == 'stems':
        return stems(job['input'], t0)
    if isinstance(job.get('input'), dict) and job['input'].get('task') == 'align':
        return align(job['input'], t0)
    if isinstance(job.get('input'), dict) and job['input'].get('task') == 'mix':
        return mix(job['input'], t0)
    p = clean_input(job.get('input'))
    try:   # 메모리 실측 (2026-11-20 · XL 로 바꾸기 전 24GB 에서 얹기 · 다시 만들기 · 직접 찍기 여유 확인)
        import torch
        torch.cuda.reset_peak_memory_stats()
    except Exception:  # noqa: BLE001
        pass
    llm = get_lm(p.get('lm'))
    dit = get_dit(p['dit'])
    from acestep.inference import GenerationConfig, GenerationParams
    tune = {'inference_steps': p['steps'], **({'shift': p['shift']} if p['shift'] else {}),
            **({'guidance_scale': p['guidance']} if p.get('guidance') and str(p.get('dit') or '').endswith(('sft', 'base')) else {})}

    cover = p['src_bytes'] is not None
    src_dir = tempfile.mkdtemp() if cover else None
    src_path = None
    if cover:
        src_path = os.path.join(src_dir, 'guide.wav' if p['src_bytes'][:4] == b'RIFF' else 'guide.mp3')
        with open(src_path, 'wb') as f:
            f.write(p['src_bytes'])
    if p.get('task') == 'repaint':
        p['src_path'] = src_path   # 끝나고 고친 구간만 이 원본에 끼워 넣어요 (2026-11-25 · yarr_splice)
        # 구간 다시 만들기: 원본 테이크의 앞뒤를 그대로 두고 고른 구간만 새로 (가사 · 곡 설명은 원본 그대로)
        params = GenerationParams(
            task_type='repaint', src_audio=src_path, repainting_start=p['repaint_start'], repainting_end=p['repaint_end'],
            caption=p['caption'], lyrics=p['lyrics'], instrumental=p['instrumental'],
            vocal_language=p['vocal_language'], bpm=p['bpm'], seed=p['seed'], **tune,
            thinking=False, use_cot_caption=False,
        )
    elif cover:
        # 커버: LM 대신 가이드 음원이 곡 구조(멜로디 · 리듬 · 코드)를 정해요
        params = GenerationParams(
            task_type='cover', src_audio=src_path, audio_cover_strength=p['cover_strength'],
            caption=p['caption'], lyrics=p['lyrics'], instrumental=p['instrumental'],
            vocal_language=p['vocal_language'], bpm=p['bpm'], seed=p['seed'], **tune,
            thinking=False, use_cot_caption=False,
        )
    else:
        params = GenerationParams(
            task_type='text2music', caption=p['caption'], lyrics=p['lyrics'], instrumental=p['instrumental'],
            vocal_language=p['vocal_language'], bpm=p['bpm'], duration=float(p['duration']), seed=p['seed'],
            **tune, thinking=True, **({'keyscale': p['keyscale']} if p.get('keyscale') else {}),
            # LM 이 곡 설명을 고쳐 쓰지 않게 (고쳐 쓰면 '여자 보컬' 같은 지시가 빠질 때가 있어요) · 구조 · 박자 계획은 그대로 LM 이 해요
            use_cot_caption=False,
        )
    if p.get('sing'):
        p['src_path'] = src_path
        p['base_path'] = src_path
        if p.get('strip'):
            if _small_gpu():   # 목소리 빼기(Demucs)는 따로 된 프로그램이라 엔진을 잠시 CPU 로 비켜 줘요
                _park_all()
            r = subprocess.run([STEMS_PY, '/app/yarr_stems.py', src_path, src_dir], capture_output=True, text=True, timeout=600)
            if r.returncode != 0:
                shutil.rmtree(src_dir, ignore_errors=True)
                raise RuntimeError(f'원곡 목소리 빼기 실패: {(r.stderr or r.stdout)[-300:]}')
            os.replace(os.path.join(src_dir, 'backing.wav'), os.path.join(src_dir, 'base_backing.wav'))
            p['base_path'] = os.path.join(src_dir, 'base_backing.wav')
        pr = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', src_path], capture_output=True, text=True)
        try:
            if float(pr.stdout.strip() or 0) > MAX_SECONDS + 5:
                raise ValueError(f'노래를 얹을 반주는 {MAX_SECONDS}초까지예요')
        except ValueError as e:
            if '반주' in str(e):
                shutil.rmtree(src_dir, ignore_errors=True)
                raise
    config = GenerationConfig(batch_size=1, use_random_seed=p['seed'] < 0,
                              seeds=None if p['seed'] < 0 else [p['seed']], audio_format='wav')
    try:
        dit = get_dit(p['dit'])   # 목소리 빼기 동안 비켜 뒀으면 다시 GPU 로
        try:
            with tempfile.TemporaryDirectory() as out:
                return _repaint_guard(_run(dit, llm, params, config, out, p, t0, cover), dit, llm, params, p, t0, src_path)
        except RuntimeError as e:
            # 안전장치 (2026-11-20): 상위 엔진이 메모리 부족이면 같은 작업 안에서 기본 엔진으로 한 번 더 (실패로 뜨지 않게)
            if not (_is_oom(e) and p.get('dit') and p['dit'] != DIT):
                raise
            print(f"{p['dit']} 메모리 부족 → 기본 엔진으로 다시", flush=True)
            import torch
            torch.cuda.empty_cache()
            p['dit_fallback'], p['dit'] = p['dit'], None
            dit = get_dit(None)
            with tempfile.TemporaryDirectory() as out:
                return _repaint_guard(_run(dit, llm, params, config, out, p, t0, cover), get_dit(None), llm, params, p, t0, src_path)
    finally:
        if src_dir:
            shutil.rmtree(src_dir, ignore_errors=True)


def _seg(r: dict | None) -> float:
    sg = ((r or {}).get('vocal_check') or {}).get('seg') or {}
    return float(sg.get('score') if sg.get('score') is not None else -1)


def _repaint_guard(r: dict, dit, llm, params, p: dict, t0: float, src_path: str | None) -> dict:
    """구간 다시 만들기 확인 (2026-11-21 · 스위치 온에서 고친 구간 가사가 뒤섞였어요):
    새로 부른 구간의 가사 순서가 어긋나면(seg.ok False) 다른 씨앗으로 한 번 더 · 둘 중 나은 쪽
    그래도 어긋나면 원본 구간 점수와 비교해서 원본이 더 나으면 repaint_kept=True (서버가 원본을 그대로 둬요)"""
    if p.get('task') != 'repaint' or p.get('instrumental'):
        return r
    sg = ((r.get('vocal_check') or {}).get('seg') or {})
    if not sg or sg.get('ok') is not False:
        return r
    from acestep.inference import GenerationConfig
    tries = [_seg(r)]
    best = r
    try:
        with tempfile.TemporaryDirectory() as out:
            r2 = _run(dit, llm, params, GenerationConfig(batch_size=1, use_random_seed=True, seeds=None, audio_format='wav'), out, p, t0, False)
        tries.append(_seg(r2))
        if _seg(r2) > _seg(best):
            best = r2
    except Exception as e:  # noqa: BLE001  두 번째가 실패하면 첫 번째로
        print(f'repaint retry skipped: {str(e)[:120]}', flush=True)
    check = {'tries': tries, 'ok': _seg(best) >= 0 and bool(((best.get('vocal_check') or {}).get('seg') or {}).get('ok'))}
    if not check['ok'] and src_path:
        ov = vocal_check(src_path, p.get('lyrics') or '', p.get('vocal_language') or 'ko', seg=(p['repaint_start'], p['repaint_end']))
        orig = float(((ov or {}).get('seg') or {}).get('score') or -1)
        check['orig'] = orig
        # 원본 구간이 원래 또렷했을 때만 원본을 지켜요 (2026-11-21 알림 꺼: 원본도 흐린 드롭 구간이면 편곡을 바꾸려는 것 → 새 판을 줘요)
        if orig >= SEG_OK and orig >= _seg(best):
            best = {**best, 'repaint_kept': True}
    best['repaint_check'] = check
    best['took'] = round(time.time() - t0, 1)
    return best


SEG_OK = 0.60   # vocal_check.py 의 SEG_OK 와 같아요

VOCAL_CHECK = os.environ.get('VOCAL_CHECK', '1') == '1'
VOCAL_PY = os.environ.get('VOCAL_CHECK_PY', '/opt/conda/bin/python')


def vocal_check(path: str, lyrics: str, lang: str, ce: bool = False, seg: tuple[float, float] | None = None) -> dict | None:
    """곡 품질 확인 (2026-11-20 v2) → vocal_check.py (따로 된 파이썬에서)
    보컬곡: {'match': 줄 맞음 비율, 'mean', 'verdict': green|yellow|red, 'worst': [낮은 두 줄 + 시간], 'chars', 'qc': 사고 검사}
    연주곡: {'qc': 사고 검사} · ce=True(운영팀 곡)면 'ce' (Audiobox 즐거움) · 못 하면 None (서버는 그냥 완성으로 봐요)"""
    if not VOCAL_CHECK or not os.path.exists(VOCAL_PY):
        return None
    lyr = None
    try:
        if lyrics:
            with tempfile.NamedTemporaryFile('w', suffix='.txt', delete=False, encoding='utf-8') as fh:
                fh.write(lyrics)
            lyr = fh.name
        cmd = [VOCAL_PY, '/app/yarr_vocal_check.py', path, lyr or '-', lang] + (['--ce'] if ce else []) + (['--seg', str(seg[0]), str(seg[1])] if seg and lyr else [])
        env = {**os.environ, 'HF_HOME': '/opt/hf_ab', 'HF_HUB_OFFLINE': '1'}
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=300, env=env)
        line = (r.stdout or '').strip().splitlines()[-1] if r.stdout.strip() else 'null'
        return json.loads(line)
    except Exception as e:  # noqa: BLE001  확인을 못 해도 곡은 그대로 돌려줘요
        print(f'vocal check skipped: {str(e)[:120]}', flush=True)
        return None
    finally:
        if lyr:
            try:
                os.unlink(lyr)
            except OSError:
                pass


def high_note(path: str, sex: str, tmp: str) -> dict | None:
    """고음 점수 (2026-11-25) → yarr_high_note.py · 사람이 듣는 mp3 에서 목소리만 뽑아(Demucs) 재요
    {'score': 0~100, 'top': 'F#5', 'hold': 초, 'cracks': 횟수, 'lift_db', 'parts': {...}} · 못 재면 None (곡은 그대로 돌려줘요)"""
    try:
        if _small_gpu():   # 목소리 빼기(Demucs)는 따로 된 프로그램이라 엔진을 잠시 CPU 로 비켜 줘요 (다음 작업 때 get_dit 가 다시 올려요)
            _park_all()
        d = tempfile.mkdtemp(dir=tmp)
        r = subprocess.run([STEMS_PY, '/app/yarr_stems.py', path, d], capture_output=True, text=True, timeout=600)
        if r.returncode != 0:
            raise RuntimeError((r.stderr or r.stdout)[-200:])
        import yarr_high_note
        res = yarr_high_note.check(os.path.join(d, 'vocals.wav'), sex)
        print(f'high note {res}'[:300], flush=True)
        return res
    except Exception as e:  # noqa: BLE001
        print(f'high note skipped: {str(e)[:160]}', flush=True)
        return None


def _pcm(path: str, sr: int = 8000):
    import numpy as np
    r = subprocess.run(['ffmpeg', '-v', 'error', '-i', path, '-ac', '1', '-ar', str(sr), '-t', '120', '-f', 'f32le', '-'], capture_output=True)
    return np.frombuffer(r.stdout, dtype=np.float32)


def _onset(x, sr: int = 8000, hop: int = 80):
    """10ms 마다 소리 세기가 '올라간 만큼' (박자 · 타격 위치) → 두 소리의 박자를 맞대 보는 데 써요"""
    import numpy as np
    n = len(x) // hop
    if n < 10:
        return np.zeros(1)
    e = np.sqrt((x[: n * hop].reshape(n, hop) ** 2).mean(1) + 1e-9)
    d = np.maximum(0, np.diff(np.log(e)))
    return (d - d.mean()) / (d.std() + 1e-9)


def sing_offset(gen_backing: str, orig: str, max_lag: float = 2.0) -> float:
    """새로 만든 반주가 원래 반주보다 몇 초 늦는지 (+ 면 늦어요) · 박자 위치끼리 맞대서 찾아요"""
    import numpy as np
    a, b = _onset(_pcm(gen_backing)), _onset(_pcm(orig))
    n = min(len(a), len(b))
    if n < 300:
        return 0.0
    a, b = a[:n], b[:n]
    L = int(max_lag * 100)
    best, lag = -1e9, 0
    for k in range(-L, L + 1):
        v = float(np.dot(a[max(0, k): n + min(0, k)], b[max(0, -k): n - max(0, k)]))
        if v > best:
            best, lag = v, k
    return lag / 100.0


def sing_mix(gen_wav: str, src_path: str, out: str) -> tuple[str, float]:
    """내 반주에 노래 얹기 (2026-11-14 · 유저 원곡을 그대로 들려줘요):
    1) 커버로 만든 곡에서 Demucs 로 목소리만 · 2) 새 반주와 원래 반주의 박자를 맞대서 어긋난 만큼 목소리를 옮기고
    3) 목소리를 다듬어(저음 잡음 컷 · 가벼운 압축) 원래 반주 위에 얹어요 → 반주는 100% 원곡"""
    d = tempfile.mkdtemp(dir=out)
    r = subprocess.run([STEMS_PY, '/app/yarr_stems.py', gen_wav, d], capture_output=True, text=True, timeout=600)
    if r.returncode != 0:
        raise RuntimeError(f'목소리 뽑기 실패: {(r.stderr or r.stdout)[-300:]}')
    voc, back = os.path.join(d, 'vocals.wav'), os.path.join(d, 'backing.wav')
    off = sing_offset(back, src_path)
    orig = os.path.join(d, 'orig.wav')
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', src_path, '-ac', '2', '-ar', '48000', orig], check=True)
    # 새 반주가 off 초 늦으면 목소리도 그만큼 늦게 들어있어요 → 앞을 잘라 당겨요 (빠르면 앞에 빈 소리를 넣어요)
    shift = f'atrim=start={off:.3f},asetpts=PTS-STARTPTS' if off > 0 else f'adelay={int(-off * 1000)}|{int(-off * 1000)}'
    vchain = f'[1:a]aresample=48000,{shift},highpass=f=90,acompressor=threshold=-20dB:ratio=2.5:attack=10:release=200:makeup=1.5,volume=1.1[v]'
    mixed = os.path.join(d, 'mix.wav')
    r = subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', orig, '-i', voc, '-filter_complex',
                        f'{vchain};[0:a][v]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[o]', '-map', '[o]', mixed],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f'얹기 실패: {r.stderr[:200]}')
    print(f'sing offset {off:+.2f}s', flush=True)
    return mixed, off


def _vram() -> dict:
    """GPU 전체 메모리 · 이번 작업 최고 사용량 (GB)"""
    try:
        import torch
        return {'gpu_gb': round(torch.cuda.get_device_properties(0).total_memory / 1024 ** 3, 1),
                'vram_peak_gb': round(torch.cuda.max_memory_allocated() / 1024 ** 3, 2),
                'gpu_name': torch.cuda.get_device_name(0)}
    except Exception:  # noqa: BLE001
        return {}


def _run(dit, llm, params, config, out: str, p: dict, t0: float, cover: bool) -> dict:
    from acestep.inference import generate_music
    result = generate_music(dit, llm, params, config, save_dir=out)
    if not result.success or not result.audios:
        raise RuntimeError(f'만들기 실패: {result.error or result.status_message}')
    a = result.audios[0]
    if p.get('sing') and p.get('src_path'):
        mixed, p['sing_offset'] = sing_mix(a['path'], p.get('base_path') or p['src_path'], out)
        a = {**a, 'path': mixed}
    if p.get('task') == 'repaint' and p.get('src_path'):
        # 구간 끼워 넣기 (2026-11-25): 모델은 곡 전체를 다시 내놓아서 할 때마다 전체 음량이 줄고 강약이 눌렸어요
        # → 새 곡에서는 고른 구간만 가져와 음량을 원본에 맞추고 짧게 겹쳐 원본에 끼워 넣어요 (구간 밖은 원본 그대로)
        try:
            import yarr_splice
            gen = a['path']
            # 끝 처리(EQ · 컴프레서)는 한 번만 (2026-11-25 실측: 끼워 넣은 뒤 곡 전체에 다시 걸어서 구간 밖이 1~3dB 줄고 강약이 눌렸어요)
            # 원본은 만들 때 이미 끝 처리를 거쳤어요 → 새 구간만 같은 처리를 한 뒤에 끼워 넣고, 끼운 뒤에는 다시 걸지 않아요
            mastered = bool(p.get('master', False) and not p.get('sing'))
            if mastered:
                gen = os.path.join(out, 'gen_master.wav')
                r = subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', a['path'], '-af', MASTER_AF, '-c:a', 'pcm_s24le', gen], capture_output=True, text=True)
                if r.returncode != 0:
                    raise RuntimeError(f'끝 처리 실패: {r.stderr[:160]}')
            spliced = os.path.join(out, 'splice.wav')
            p['splice'] = {**yarr_splice.splice(p['src_path'], gen, p['repaint_start'], p['repaint_end'], spliced), 'mastered': mastered}
            a = {**a, 'path': spliced}
            print(f"splice {p['splice']}", flush=True)
        except Exception as e:   # noqa: BLE001 — 끼워 넣지 못하면 예전처럼 새 곡 전체를 돌려줘요
            print(f'splice skip: {e!r}'[:200], flush=True)
    data = encode_mp3(a['path'], master=p.get('master', False) and not p.get('sing') and not p.get('splice'), level=not p.get('task'))   # 새로 만든 곡만 (구간 다시 만들기는 원곡과 같은 음량이어야 해요)
    # 품질 확인은 사람이 실제로 듣는 mp3 로 (찢어짐 · 먹먹함 검사가 음량 맞춘 결과와 같아야 해요)
    with tempfile.NamedTemporaryFile(suffix='.mp3', delete=False) as fh:
        fh.write(data)
    try:
        vc = vocal_check(fh.name, '' if p.get('instrumental') else (p.get('lyrics') or ''), p.get('vocal_language') or 'ko', ce=p.get('aesthetics', False),
                         seg=(p['repaint_start'], p['repaint_end']) if p.get('task') == 'repaint' else None)
        hn = high_note(fh.name, p['high'], out) if p.get('high') and not p.get('task') else None   # 새로 만든 곡만
    finally:
        os.unlink(fh.name)
    seed = (a.get('params') or {}).get('seed')
    sr = a.get('sample_rate') or 48000
    t = a.get('tensor')
    seconds = round(t.shape[-1] / sr, 1) if t is not None else p['duration']
    return {
        'audio_b64': base64.b64encode(data).decode('ascii'),
        'format': 'mp3',
        'seconds': seconds,
        'sample_rate': sr,
        'seed': seed,
        'took': round(time.time() - t0, 1),
        'model': f'ace-step-1.5:{DIT}+{LM}',
        'task': p.get('task') or ('cover' if cover else 'text2music'),
        'repaint': [p['repaint_start'], p['repaint_end']] if p.get('task') == 'repaint' else None,
        'splice': p.get('splice'),
        'cover_strength': p['cover_strength'] if cover else None,
        'guide': p.get('guide', False),
        'dit': p.get('dit') or DIT, 'shift': p.get('shift') or 1.0, 'steps': p.get('steps', 8), 'master': p.get('master', False), 'lm': p.get('lm') or LM, 'guidance': p.get('guidance'),
        'keyscale': p.get('keyscale') or None,
        'vocal_check': vc,
        'high_note': hn,
        **({'dit_fallback': p['dit_fallback']} if p.get('dit_fallback') else {}),
        **_vram(),
        'sing': p.get('sing', False), 'sing_offset': p.get('sing_offset'), 'strip': p.get('strip', False),
    }


if __name__ == '__main__':
    import runpod
    if os.environ.get('PRELOAD', '1') == '1':
        load_models()   # 작업자가 켜질 때 미리 불러 두면 첫 요청이 빨라요
    runpod.serverless.start({'handler': handler})
