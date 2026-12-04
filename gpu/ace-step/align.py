"""구간 찾기 (2026-11-07): 곡 전체를 받아 적어 노래 줄이 몇 초에 나오는지 JSON 한 줄로 출력해요.
서버 함수가 이 시간으로 1절 · 후렴 · 브릿지 버튼의 정확한 시작/끝을 맞춰요.
ACE-Step 가상환경과 섞이지 않게 이미지 기본 파이썬(/opt/conda)에서 따로 돌려요 (vocal_check.py 와 같은 모델).
  사용: python align.py <음원 경로> <ko|en|ja>  →  {"segments": [[시작초, 끝초, "받아 적은 글"], ...], "took": 초}

가사 줄 맞추기 (2026-11-12 · 🎬 MV 가사 싱크): 받아쓰기(whisper base)는 노래를 거의 못 알아들어서 줄 시간이 엉망이었어요.
가사를 이미 알고 있으니 '받아 적기' 대신 '이 글자가 몇 초에 나오는지'만 찾아요 (강제 정렬 · MMS 300M forced aligner + torchaudio forced_align).
  1) Demucs 로 보컬만 분리 (반주가 섞이면 정확도가 떨어져요 · 실패하면 원곡 그대로)
  2) 가사를 로마자로 바꿔 (한글 자모 → 라틴 · 영어는 그대로 · 일본어 가나) 줄 사이에 '아무 소리' 칸(*)을 끼워 한 번에 맞춰요
  사용: python align.py <음원 경로> <ko|en|ja> <가사 줄 JSON 파일>
        →  {"lines": [[시작초, 끝초, 점수] 또는 null, ...], "vocals": true|false, "took": 초}
           (줄 순서 = 넣은 순서 · 점수 0~1 · 글자가 하나도 없는 줄은 null)
  강제 정렬이 실패하면 예전처럼 받아쓰기 결과(segments)를 돌려줘요.

가수가 건너뛴 줄 (2026-11-13 · engine 2): AI 가수가 가사를 다 부르지 않고 몇 줄을 건너뛰거나 순서를 바꾸면
강제 정렬은 '모든 줄을 순서대로 불렀다'고 보고 맞추기 때문에 그 줄부터 뒤가 줄줄이 밀렸어요 (「오늘도 버텼다」: 1절 8줄 중 6줄만 부르고 바로 후렴).
  3) 보컬을 whisper small 로 낱말 시간까지 받아 적고, 가사 줄과 '건너뛰기를 허용하는' 순서 맞추기(DP)로 짝을 지어요
  4) 짝이 맞은 줄: 강제 정렬 시간이 2.5초 안에서 맞으면 강제 정렬(더 정확) · 아니면 받아쓰기 시간
     받아쓰기가 충분히 알아들었는데(줄 절반 이상 짝) 짝이 없는 줄 = 부르지 않은 줄 → [-1, -1, -1] (서버가 화면에서 빼요)
  출력에 "engine": 2 · "matched": 짝 지은 줄 수 를 더해요.
실제로 부른 순서 (engine 3 · 같은 날): 가수가 후렴을 더 부르거나 절 순서를 바꾸면 가사 순서로 맞추는 것 자체가 틀려요.
  5) 받아 적은 낱말을 처음부터 따라가며 지금 부르는 줄을 찾아 "heard": [[시작, 끝, 줄 번호, 닮은 정도], ...] 로 줘요 (서버가 이걸로 MV 구간을 만들어요).
줄 시작 맞추기 (engine 5 · 2026-12-05): 6) 보컬 소리 크기로 줄 시작을 실제 목소리 시작에 맞추고 빠진 반복 줄을 채워요 (아래 vocal_env · snap · fill_missing)."""
import json
import re
import subprocess
import sys
import time

# 한글 음절 → 로마자 (MMS_FA 가 배운 표기(uroman)에 가깝게 · 소리 나는 대로가 아니라 글자 그대로)
_CHO = ['g', 'kk', 'n', 'd', 'tt', 'r', 'm', 'b', 'pp', 's', 'ss', '', 'j', 'jj', 'ch', 'k', 't', 'p', 'h']
_JUNG = ['a', 'ae', 'ya', 'yae', 'eo', 'e', 'yeo', 'ye', 'o', 'wa', 'wae', 'oe', 'yo', 'u', 'wo', 'we', 'wi', 'yu', 'eu', 'ui', 'i']
_JONG = ['', 'g', 'kk', 'gs', 'n', 'nj', 'nh', 'd', 'l', 'lg', 'lm', 'lb', 'ls', 'lt', 'lp', 'lh', 'm', 'b', 'bs', 's', 'ss', 'ng', 'j', 'ch', 'k', 't', 'p', 'h']
_KANA = dict(zip(
    'あいうえおかきくけこさしすせそたちつてとなにぬねのはひふへほまみむめもやゆよらりるれろわをんがぎぐげござじずぜぞだぢづでどばびぶべぼぱぴぷぺぽぁぃぅぇぉゃゅょっー',
    ['a', 'i', 'u', 'e', 'o', 'ka', 'ki', 'ku', 'ke', 'ko', 'sa', 'shi', 'su', 'se', 'so', 'ta', 'chi', 'tsu', 'te', 'to',
     'na', 'ni', 'nu', 'ne', 'no', 'ha', 'hi', 'fu', 'he', 'ho', 'ma', 'mi', 'mu', 'me', 'mo', 'ya', 'yu', 'yo',
     'ra', 'ri', 'ru', 're', 'ro', 'wa', 'o', 'n', 'ga', 'gi', 'gu', 'ge', 'go', 'za', 'ji', 'zu', 'ze', 'zo',
     'da', 'ji', 'zu', 'de', 'do', 'ba', 'bi', 'bu', 'be', 'bo', 'pa', 'pi', 'pu', 'pe', 'po',
     'a', 'i', 'u', 'e', 'o', 'ya', 'yu', 'yo', '', '']))
_OK = set("abcdefghijklmnopqrstuvwxyz'")


def romanize(text: str) -> str:
    """가사 한 줄 → MMS_FA 글자(a~z · ')만 남긴 로마자. 괄호 속 애드리브 · 숫자 · 기호 · 한자는 빼요."""
    out = []
    depth = 0
    for ch in text:
        if ch in '([（［':
            depth += 1
            continue
        if ch in ')]）］':
            depth = max(0, depth - 1)
            continue
        if depth:
            continue
        o = ord(ch)
        if 0xAC00 <= o <= 0xD7A3:
            s = o - 0xAC00
            out.append(_CHO[s // 588] + _JUNG[(s % 588) // 28] + _JONG[s % 28])
        elif 0x30A1 <= o <= 0x30F6:   # 가타카나 → 히라가나 표로
            out.append(_KANA.get(chr(o - 0x60), ''))
        elif ch in _KANA:
            out.append(_KANA[ch])
        else:
            c = ch.lower()
            if c in _OK:
                out.append(c)
            elif c in '’`':
                out.append("'")
    return ''.join(out)


def _vocals_16k(path: str):
    """Demucs 로 보컬만 → 16kHz 모노 (실패하면 None)"""
    try:
        import torch
        import torchaudio
        from demucs.apply import apply_model
        from demucs.audio import AudioFile
        from demucs.pretrained import get_model
        model = get_model('htdemucs')
        model.eval()
        dev = 'cuda' if torch.cuda.is_available() else 'cpu'
        wav = AudioFile(path).read(streams=0, samplerate=model.samplerate, channels=model.audio_channels)
        wav = wav[:, : model.samplerate * 300]
        ref = wav.mean(0)
        wav = (wav - ref.mean()) / (ref.std() + 1e-8)

        def run(d):
            model.to(d)
            with torch.no_grad():
                return apply_model(model, wav[None], device=d, shifts=1, split=True, overlap=0.25, progress=False)[0]
        try:
            src = run(dev)
        except RuntimeError:   # GPU 메모리가 모자라면 CPU 로
            if dev == 'cpu':
                raise
            torch.cuda.empty_cache()
            src = run('cpu')
        v = src[list(model.sources).index('vocals')].mean(0).cpu()
        model.to('cpu')
        del src
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        return torchaudio.functional.resample(v, model.samplerate, 16000)
    except Exception as e:   # noqa: BLE001
        print(f'vocals skip: {e!r}'[:300], file=sys.stderr)
        return None


def _mix_16k(path: str):
    import numpy as np
    import torch
    r = subprocess.run(['ffmpeg', '-v', 'error', '-i', path, '-t', '300', '-ac', '1', '-ar', '16000', '-f', 'f32le', '-'],
                       capture_output=True, check=False)
    return torch.from_numpy(np.frombuffer(r.stdout, dtype=np.float32).copy())


def forced_lines(path: str, lines: list) -> dict:
    """가사 줄(부르는 순서) → 줄마다 [시작, 끝, 점수]"""
    import torch
    import torchaudio.functional as F
    roman = [romanize(str(x)) for x in lines]
    if sum(1 for r in roman if r) < 2:
        raise ValueError('맞출 글자가 없어요')
    wav = _vocals_16k(path)
    vocals = wav is not None
    if wav is None:
        wav = _mix_16k(path)
    if wav.numel() < 16000:
        raise ValueError('음원이 너무 짧아요')
    peak = float(wav.abs().max()) or 1.0
    wav = wav / peak * 0.9
    # 정렬 모델: MMS 300M forced aligner (torchaudio MMS_FA 와 같은 MMS 계열 · Hugging Face safetensors · 빌드 때 /opt/mms_fa 에 받아 둬요).
    # torchaudio 의 MMS_FA 는 받는 서버(dl.fbaipublicfiles.com) 인증서가 만료돼 받지 못했어요 (2026-11-12).
    import json as _json
    import os
    from transformers import Wav2Vec2ForCTC
    mdir = os.environ.get('YARR_MMS_FA', '/opt/mms_fa')
    with open(os.path.join(mdir, 'vocab.json'), encoding='utf-8') as f:
        vocab = _json.load(f)
    dic = {c: i for c, i in vocab.items() if len(c) == 1}
    star = len(vocab)

    def emit(dev):
        model = Wav2Vec2ForCTC.from_pretrained(mdir, use_safetensors=True).to(dev).eval()
        # 30초씩 (앞뒤 2초 겹쳐서 가장자리는 버려요) — 한 번에 넣으면 메모리가 곡 길이의 제곱으로 들어요
        sr, win, ctx, hop = 16000, 30, 2, 320
        outs = []
        with torch.inference_mode():
            for s in range(0, wav.numel(), win * sr):
                a, b = max(0, s - ctx * sr), min(wav.numel(), s + (win + ctx) * sr)
                x = wav[a:b]
                x = (x - x.mean()) / torch.sqrt(x.var() + 1e-7)   # do_normalize (Wav2Vec2FeatureExtractor 와 같게)
                e = model(x[None].to(dev)).logits
                e = torch.log_softmax(e[0].float(), dim=-1).cpu()
                lo = (s - a) // hop
                hi = lo + min(win * sr, wav.numel() - s) // hop
                outs.append(e[lo:hi])
        del model
        return torch.cat(outs, 0)
    dev = 'cuda' if torch.cuda.is_available() else 'cpu'
    try:
        em = emit(dev)
    except RuntimeError:
        if dev == 'cpu':
            raise
        torch.cuda.empty_cache()
        em = emit('cpu')
    em = torch.cat([em, torch.zeros(em.size(0), 1)], dim=1)   # '*' = 아무 소리나 (전주 · 간주 · 애드리브를 흡수)
    # 목표 글자열: * 줄1 * 줄2 * … 줄N *
    targets, owner = [star], [-1]
    for i, r in enumerate(roman):
        ids = [dic[c] for c in r if c in dic]
        if not ids:
            continue
        targets += ids
        owner += [i] * len(ids)
        targets.append(star)
        owner.append(-1)
    if len(targets) > em.size(0):
        raise ValueError('가사가 곡 길이보다 길어요')
    al, sc = F.forced_align(em[None], torch.tensor([targets], dtype=torch.int32), blank=0)
    spans = F.merge_tokens(al[0], sc[0].exp())
    sec = wav.numel() / 16000 / em.size(0)   # 프레임 하나의 길이 (약 0.02초)
    got = {}
    for k, sp in enumerate(spans):
        i = owner[k]
        if i < 0:
            continue
        g = got.setdefault(i, [sp.start, sp.end, 0.0, 0])
        g[1] = sp.end
        g[2] += float(sp.score)
        g[3] += 1
    out = []
    for i in range(len(lines)):
        g = got.get(i)
        out.append([round(g[0] * sec, 2), round(g[1] * sec, 2), round(g[2] / max(1, g[3]), 3)] if g else None)
    return {'lines': out, 'vocals': vocals, '_wav': wav}


def _key(s: str) -> str:
    """비교용: 괄호 속 애드리브를 빼고 글자(한글 · 가나 · 한자 · 영숫자)만"""
    s = re.sub(r'\([^)]*\)', '', str(s))
    return re.sub(r'[^0-9A-Za-z\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7a3]', '', s).lower()


_WHISPER = {}


def _whisper(cpu_only: bool = False):
    """받아쓰기 모델 (2026-11-13 engine 4): large-v3-turbo 가 있으면 그걸로 (한국어 노래를 small 보다 훨씬 잘 알아들어요).
    GPU 가 되면 GPU(float16) · 안 되면 CPU(int8) · turbo 가 없으면 small → base"""
    import os
    from faster_whisper import WhisperModel
    if 'm' in _WHISPER and not (cpu_only and _WHISPER['m'][2] != 'cpu'):
        return _WHISPER['m']
    names = [n for n, d in (('large-v3-turbo', 'models--mobiuslabsgmbh--faster-whisper-large-v3-turbo'),
                            ('small', 'models--Systran--faster-whisper-small'), ('base', 'models--Systran--faster-whisper-base'))
             if os.path.isdir(f'/opt/whisper/{d}')] or ['base']
    last = None
    for name in names:
        for dev, ct in ((('cuda', 'float16'),) if not cpu_only else ()) + (('cpu', 'int8'),):
            try:
                m = WhisperModel(name, device=dev, compute_type=ct, download_root='/opt/whisper')
                _WHISPER['m'] = (m, name, dev)
                return _WHISPER['m']
            except Exception as e:   # noqa: BLE001
                last = e
    raise RuntimeError(f'whisper load failed: {last!r}')


def heard_words(audio, lang: str) -> list:
    """소리(16kHz numpy) → 낱말마다 [시작, 끝, 글자]"""
    def run(model):
        segs, _ = model.transcribe(audio, language=lang if lang in ('ko', 'en', 'ja') else None, beam_size=5,
                                   word_timestamps=True, condition_on_previous_text=False, vad_filter=False)
        return list(segs)
    try:
        segs = run(_whisper()[0])
    except Exception:   # noqa: BLE001 — GPU 라이브러리(cuDNN 등)가 없으면 받아 적는 중에 실패해요 → CPU 로
        if _whisper()[2] == 'cpu':
            raise
        _WHISPER.clear()
        segs = run(_whisper(cpu_only=True)[0])
    out = []
    for sg in segs:
        for w in (sg.words or []):
            k = _key(w.word)
            if k:
                out.append([float(w.start), float(w.end), k])
    return out[:3000]


def match_lines(lines: list, words: list) -> list:
    """가사 줄(부르는 순서) ↔ 받아 적은 낱말: 줄 · 낱말 건너뛰기를 허용하는 순서 맞추기.
    줄마다 [시작, 끝, 닮은 정도] 또는 None (짝 없음)"""
    from difflib import SequenceMatcher
    L = [_key(x) for x in lines]
    n, m = len(L), len(words)
    if not n or not m:
        return [None] * n
    dp = [[0.0] * (m + 1) for _ in range(n + 1)]
    ch = [[None] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        li = L[i]
        for j in range(m, -1, -1):
            best, c = dp[i + 1][j], 0          # 0: 이 줄은 안 불렀어요
            if j < m and dp[i][j + 1] > best:
                best, c = dp[i][j + 1], 1      # 1: 이 낱말은 애드리브 · 잘못 들은 말
            if li and j < m:
                s = ''
                for k in range(j, min(m, j + 16)):
                    s += words[k][2]
                    if len(s) > len(li) * 1.6 + 2:
                        break
                    if len(s) < len(li) * 0.5:
                        continue
                    r = SequenceMatcher(None, li, s, autojunk=False).ratio()
                    if r >= 0.55:
                        v = r * len(li) + dp[i + 1][k + 1]
                        if v > best:
                            best, c = v, (k + 1, r)
            dp[i][j], ch[i][j] = best, c
    out, i, j = [None] * n, 0, 0
    while i < n and j <= m:
        c = ch[i][j]
        if c == 0 or c is None:
            i += 1
        elif c == 1:
            j += 1
        else:
            k, r = c
            out[i] = [round(words[j][0], 2), round(words[k - 1][1], 2), round(r, 3)]
            i, j = i + 1, k
    return out


def heard_lines(lines: list, words: list) -> list:
    """실제로 부른 순서 (engine 3 · 2026-11-13): 받아 적은 낱말을 처음부터 따라가며 '지금 부르는 가사 줄'을 찾아요.
    가사 순서와 상관없이 후렴을 몇 번 반복하든, 어떤 줄을 건너뛰든 그대로 따라가요.
    → [[시작, 끝, 줄 번호(넣은 순서에서 그 글귀가 처음 나온 번호), 닮은 정도], ...] (시간 순)"""
    from difflib import SequenceMatcher
    uniq, seen = [], set()
    for i, ln in enumerate(lines):
        k = _key(ln)
        if len(k) >= 2 and k not in seen:
            seen.add(k)
            uniq.append((k, i))
    m = len(words)
    if not uniq or not m:
        return []
    best = [0.0] * (m + 1)
    ch = [None] * (m + 1)
    for j in range(m - 1, -1, -1):
        b, c, s = best[j + 1], None, ''
        for k in range(j, min(m, j + 16)):
            # 낱말 사이가 3초 넘게 비면 한 줄로 묶지 않아요 (2026-11-14 「야르르」: 간주 앞 잡음 한 낱말 111초 + 138초 후렴 → 31초짜리 한 줄)
            if k > j and words[k][0] - words[k - 1][1] > 3.0:
                break
            s += words[k][2]
            for key, i in uniq:
                # 줄 반쪽만으로 짝을 짓지 않게 (반쪽 두 번이 한 줄보다 점수가 높아지는 걸 막아요): 길이 80% 이상 · 닮음 0.7 이상
                if len(s) > len(key) * 1.5 + 2 or len(s) < len(key) * 0.8:
                    continue
                r = SequenceMatcher(None, key, s, autojunk=False).ratio()
                if r >= 0.7:
                    v = r * len(key) + best[k + 1]
                    if v > b:
                        b, c = v, (k + 1, i, r)
        best[j], ch[j] = b, c
    out, j = [], 0
    while j < m:
        c = ch[j]
        if c is None:
            j += 1
            continue
        k, i, r = c
        out.append([round(words[j][0], 2), round(words[k - 1][1], 2), i, round(r, 3)])
        j = k
    return out


def union_heard(*runs: list) -> list:
    """여러 번 받아 적은 결과(원곡 · 보컬만)를 합쳐요 (2026-11-13 engine 4): 한쪽이 놓친 줄을 다른 쪽이 찾아요.
    시간이 절반 넘게 겹치는 둘은 닮음이 높은 쪽만 남겨요"""
    items = sorted((x for r in runs for x in (r or [])), key=lambda x: (-x[3], x[0]))
    keep = []
    for x in items:
        clash = False
        for y in keep:
            ov = min(x[1], y[1]) - max(x[0], y[0])
            if ov > 0.5 * min(x[1] - x[0], y[1] - y[0]):
                clash = True
                break
        if not clash:
            keep.append(x)
    return sorted(keep, key=lambda x: x[0])


# ── engine 5 (2026-12-05) · 줄 시작을 실제 목소리 시작에 맞추기 + 빠진 후렴 줄 채우기 ──────────────────────
# 실제 곡 11개로 잰 결과: 받아쓰기(whisper)는 쉬었다 다시 부르는 줄의 시작을 앞 소절 끝에 붙여 1~2초 일찍 잡고,
# '메리 메리' → '매니매리' 처럼 받아 적으면 반복 후렴 줄을 통째로 놓쳤어요 (「메리 메리 크리스마스」 2절 · 후렴 2줄).
# 보컬만 뽑은 소리의 크기(dB)로 '조용함 → 목소리' 가 되는 순간을 찾아 줄 시작을 옮기고,
# 들린 두 줄 사이에 부르는 순서상 1~3줄이 비었고 그 사이에 목소리가 있으면 그 줄을 끼워 넣어요.
import numpy as np  # noqa: E402

def vocal_env(v16, hop=0.02):
    h = int(16000 * hop); n = len(v16) // h
    e = np.sqrt((v16[:n * h].reshape(n, h) ** 2).mean(1) + 1e-12)
    ref = np.percentile(e, 95) + 1e-9
    return 20 * np.log10(e / ref), hop

def _onsets(db, hop, a, b, quiet=-26.0, loud=-20.0, min_quiet=0.15, **_):
    """[a, b) 안에서 '조용함(min_quiet 이상 · quiet dB 아래) → 목소리(loud dB 위)' 로 바뀌는 시간 (오르기 시작한 칸)"""
    i0, i1 = max(1, int(a / hop)), min(len(db) - 1, int(b / hop))
    nq = max(1, int(min_quiet / hop))
    out = []; q = 0
    for i in range(max(1, i0 - nq), i1):
        if db[i] < quiet:
            q += 1; continue
        if q >= nq and i >= i0:
            # 0.3초 안에 loud 를 넘어야 진짜 목소리
            if (db[i:i + int(0.5 / hop)] > loud).any():
                out.append(round(i * hop, 2))
        q = 0
    return out

def _active(db, hop, a, b, loud=-20.0):
    i0, i1 = max(0, int(a / hop)), min(len(db), int(b / hop))
    return float((db[i0:i1] > loud).sum() * hop) if i1 > i0 else 0.0

def _spaced(ons, gap=1.5):
    """너무 붙은 목소리 시작(한 소절 안의 숨 고르기)은 하나로 (2026-12-05 「새벽 두 시 메시지」: 0.46초 차이 두 줄)"""
    out = []
    for t in ons:
        if not out or t - out[-1] >= gap:
            out.append(t)
    return out

def snap(heard, db, hop):
    """줄 시작을 실제 목소리 시작에 맞춰요.
    앞으로: 받아쓰기 시작 뒤 0.7초 안쪽만 목소리(앞 줄 꼬리)가 있고 그 뒤에 쉼 → 목소리가 다시 나오는 곳
    뒤로: 받아쓰기 시작 1.5초 앞에서 이미 목소리가 시작해 쭉 이어지면 → 그 시작"""
    out = []; prev_end = 0.0
    for h in heard:
        s, e = float(h[0]), float(h[1])
        ns = s
        if len(h) > 4 and h[4] == 'fill':   # 채운 줄은 이미 목소리 시작에 있어요
            out.append(list(h)); prev_end = s + 1.0; continue
        fwd = [t for t in _onsets(db, hop, s, min(s + 4.0, max(e - 0.3, s + 2.5)), min_quiet=0.25) if t > s + 0.05]
        if fwd and _active(db, hop, s, fwd[0]) < 0.7:
            ns = fwd[0]
        else:
            # 1초 넘게 앞당기는 건 받아쓰기 30초 창 경계(30·60·90초…)에서만 (2026-12-05 「새벽 두 시 메시지」 133.5초 → 131.5 오류)
            reach = 2.5 if min(s % 30.0, 30.0 - s % 30.0) < 0.4 else 1.0
            back = [t for t in _onsets(db, hop, max(prev_end, s - reach), s + 0.05, min_quiet=0.4) if t <= s]
            if back:
                t = back[-1]
                if _active(db, hop, t, s, loud=-26.0) >= 0.75 * (s - t):
                    ns = t
        if out and ns < out[-1][0] + 0.8:
            ns = s if s >= out[-1][0] + 0.8 else ns
        out.append([round(ns, 2), h[1], h[2], h[3]] + list(h[4:]))
        prev_end = max(ns + 1.0, float(h[1]) - 0.3)
    return out

def fill_missing(heard, lines, blocks=None, db=None, hop=0.02):
    """들린 두 줄 사이에 빠진 줄 채우기 (최대 3줄). '앞 줄' 후보 = 가사 순서의 바로 앞 줄 + 받아쓰기에서 실제로 앞에 온 줄(반복 후렴).
    h1 에서 h2 까지 이어지는 줄 사슬을 찾고, 그 사이에 목소리가 충분할 때만 목소리 시작 시간에 끼워 넣어요."""
    key = lambda t: ''.join(str(t).split())
    first = {}
    for i, l in enumerate(lines):
        first.setdefault(key(l), i)
    # 앞 줄 후보: 부르는 순서(반복 포함)에서 바로 앞에 오는 줄
    pred = {}
    for a_, b_ in zip(lines, lines[1:]):
        x, y = first[key(a_)], first[key(b_)]
        if x != y:
            pred.setdefault(y, set()).add(x)
    for x, y in zip(heard, heard[1:]):
        if y[0] - x[1] < 4.0 and x[2] != y[2]:
            pred.setdefault(y[2], set()).add(x[2])
    def chain(h1i, h2i):
        # h2 앞으로 거슬러 h1 까지 가는 가장 짧은 사슬 (중간 줄 1~3개)
        frontier = [[h2i]]
        for _ in range(4):
            nxt = []
            for path in frontier:
                for p in pred.get(path[0], ()):
                    if p == h1i:
                        mid = path[:-1]
                        if 1 <= len(mid) <= 3:
                            return mid
                        continue
                    if p not in path:
                        nxt.append([p] + path)
            frontier = nxt
        return None
    gaps = sorted(y[0] - x[0] for x, y in zip(heard, heard[1:]) if 0 < y[0] - x[0] < 8)
    med = gaps[len(gaps) // 2] if gaps else 2.5
    out = []
    # 곡 첫 줄들 (2026-12-05 「붕어빵 산타」: 1절 첫 두 줄을 못 알아들었어요) → 첫 들린 줄 앞 목소리 시작에
    if heard and db is not None and 1 <= heard[0][2] <= 3 and heard[0][2] < len(lines) and first.get(key(lines[0])) == 0:
        h = heard[0]
        miss = list(range(0, h[2]))
        a, b = max(0.0, h[0] - 6.0 * len(miss) - 4), h[0] - 0.4   # 「잘 버텼어」: 첫 줄이 8초 앞
        ons = _spaced([t for t in _onsets(db, hop, a, b, min_quiet=0.4) if t < b])
        if ons and b - ons[0] >= 1.5 * len(miss) and _active(db, hop, ons[0], b, loud=-26.0) > 0.5 * (b - ons[0]):
            # 빠진 줄은 첫 들린 줄 바로 앞 소절들 (더 앞은 전주 허밍 · 애드리브일 때가 많아요)
            if len(ons) >= len(miss):
                ts = [round(float(x), 2) for x in ons[-len(miss):]]
            else:
                ts = [round(float(x), 2) for x in np.linspace(ons[0], b, len(miss) + 1)[:-1]]
            for q, t in zip(miss, ts):
                out.append([t, round(t + 1.5, 2), q, 0.5])
    for h2 in heard:
        h1 = out[-1] if out else None
        miss = chain(h1[2], h2[2]) if h1 is not None and h1[2] != h2[2] else None
        if miss and db is not None:
            a = h1[0] + 1.5   # h1 은 이미 목소리 시작에 맞춘 시간 (2026-12-05 「굳은살」: 맞추기 전 시간으로 채워 두 줄이 겹쳤어요)
            b = h2[0] - 0.4
            span = h2[0] - h1[0]
            # 두 줄이 바로 이어 부르는 사이로도 알려져 있으면 자리가 넉넉할 때만 (「하이파이브」: 후렴→후렴 사이에 브리지를 잘못 끼웠어요)
            direct = h1[2] in pred.get(h2[2], ())
            lo = (0.85 if direct else 0.6) * med * (len(miss) + 1)
            # 너무 길게 비면 어디서 부르는지 몰라요 (애드리브 · 간주) → 채우지 않아요
            if b - a >= 1.2 * len(miss) and lo <= span <= max(2.0 * med * (len(miss) + 1), 12.0):
                ons = _spaced([t for t in _onsets(db, hop, a, b, min_quiet=0.25) if t < b])
                act = (db[int(a / hop):int(b / hop)] > -26).mean() if b > a else 0
                if act > 0.35:
                    ts = ons[:len(miss)] if len(ons) >= len(miss) else None
                    # 줄 간격이 평소의 절반도 안 되면 목소리 시작 대신 고르게 (2026-12-05 「새벽 두 시 메시지」)
                    if ts and any(y - x < 0.5 * med for x, y in zip(ts + [h2[0]], ts[1:] + [h2[0]]) if y > x) :
                        ts = list(np.linspace(ts[0], b, len(miss) + 1)[:-1])
                    if ts is None:
                        t0 = ons[0] if ons else max(a, h1[1] - 0.5)
                        ts = list(np.linspace(t0, b, len(miss) + 1)[:-1])
                    for q, t in zip(miss, ts):
                        out.append([round(float(t), 2), round(float(t) + 1.5, 2), q, 0.5, 'fill'])
        out.append(list(h2))
    out.sort(key=lambda x: x[0])
    return out
def merge(fa: list, wm: list) -> tuple:
    """강제 정렬 + 받아쓰기 짝 → 최종 줄 시간 · 짝 지은 수. 부르지 않은 줄은 [-1, -1, -1]"""
    n = len(wm)
    hit = sum(1 for x in wm if x)
    sure = n > 0 and hit >= max(2, n * 0.5)   # 받아쓰기를 믿을 만해요
    out = []
    for i in range(n):
        f = fa[i] if i < len(fa) else None
        w = wm[i]
        if w:
            out.append(f if f and f[2] >= 0.35 and abs(f[0] - w[0]) <= 2.5 else [w[0], w[1], round(max(0.5, w[2]), 3)])
        elif f and f[2] >= 0.5:
            out.append(f)
        elif sure:
            out.append([-1, -1, -1])
        else:
            out.append(f)
    # 시간 순서가 거꾸로 가는 줄은 모름으로 (서버가 앞뒤 사이로 나눠요)
    last = -1.0
    for i, x in enumerate(out):
        if x and x[0] >= 0:
            if x[0] < last + 0.3:
                out[i] = None
            else:
                last = x[0]
    return out, hit


def transcribe(path: str, lang: str) -> list:
    import numpy as np
    from faster_whisper import WhisperModel
    r = subprocess.run(['ffmpeg', '-v', 'error', '-i', path, '-t', '300', '-ac', '1', '-ar', '16000', '-f', 'f32le', '-'],
                       capture_output=True, check=False)
    audio = np.frombuffer(r.stdout, dtype=np.float32)
    if audio.size < 16000:
        return []
    model = WhisperModel('base', device='cpu', compute_type='int8', download_root='/opt/whisper')
    segs, _ = model.transcribe(audio, language=lang if lang in ('ko', 'en', 'ja') else None, beam_size=1,
                               vad_filter=True, condition_on_previous_text=False)
    out = [[round(x.start, 2), round(x.end, 2), x.text.strip()[:80]] for x in segs
           if (x.no_speech_prob or 0) < 0.8 and x.text.strip()]
    return out[:400]


def main() -> None:
    path, lang = sys.argv[1], sys.argv[2]
    t0 = time.time()
    res = {}
    if len(sys.argv) > 3:
        try:
            with open(sys.argv[3], encoding='utf-8') as f:
                lines = json.load(f)
            lines = [str(x) for x in lines][:300]
            res = forced_lines(path, lines)
            wav = res.pop('_wav', None)
            try:   # 가수가 건너뛴 줄 찾기 (실패하면 강제 정렬 결과만)
                # 받아쓰기는 원곡(반주 포함)으로 먼저: small 로는 보컬만 뽑은 소리보다 오히려 잘 알아들었어요 (2026-11-13 「오늘도 버텼다」 비교)
                words = heard_words(_mix_16k(path).numpy(), lang)
                wm = match_lines(lines, words)
                res['lines'], res['matched'] = merge(res['lines'], wm)
                heard = heard_lines(lines, words)
                # engine 4: 보컬만 뽑은 소리로 한 번 더 받아 적어 합쳐요 (반주가 큰 구간에서 놓친 줄 · 「오늘도 버텼다」 절 뒷부분 8줄)
                if wav is not None and res.get('vocals'):
                    try:
                        heard = union_heard(heard, heard_lines(lines, heard_words(wav.numpy(), lang)))
                    except Exception as e:   # noqa: BLE001
                        res['vocal_heard_error'] = repr(e)[:200]
                # engine 5: 보컬 소리로 줄 시작 맞추기 · 빠진 줄 채우기 (실패하면 engine 4 결과 그대로)
                if wav is not None and res.get('vocals'):
                    try:
                        db, hop = vocal_env(wav.numpy().astype('float32'))
                        heard = fill_missing(snap(heard, db, hop), lines, None, db, hop)
                        heard = [[float(x[0]), float(x[1]), int(x[2]), float(x[3])] for x in heard]
                        res['refined'] = True
                    except Exception as e:   # noqa: BLE001
                        res['refine_error'] = repr(e)[:200]
                res['heard'] = heard[:600]   # 실제로 부른 순서
                res['whisper'] = _whisper()[1] + '/' + _whisper()[2]
                res['engine'] = 5
            except Exception as e:   # noqa: BLE001
                res['wm_error'] = repr(e)[:200]
        except Exception as e:   # noqa: BLE001 — 실패하면 아래 받아쓰기로
            res = {'fa_error': repr(e)[:200]}
    if 'lines' not in res:
        res['segments'] = transcribe(path, lang)
    res['took'] = round(time.time() - t0, 1)
    print(json.dumps(res, ensure_ascii=False))


if __name__ == '__main__':
    main()
