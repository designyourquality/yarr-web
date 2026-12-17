"""YARR 연주곡 말소리 점검 (2026-12-17 · 읽기 전용)

연주곡(가사 없는 곡)인데 사람 말소리(회의 녹음 · 안내 방송 같은 것)가 섞여 생성된 곡을 찾아요.
계기: 스테이션 #북카페/서점 「도서관 오후」(YARR ORIGINALS · Stable Audio 3)에서 영어 회의 · 손 씻기 안내 음성이 나옴.
  - 음원 주소는 모두 YARR 저장소였어요 (외부 더미 주소 0곡) → 파일 안에 말소리가 섞여 생성된 것
  - 공개(ACTIVE) 연주곡을 하나씩 받아 faster-whisper 로 받아쓰기(언어 자동 · 말소리 구간만) → 말한 시간 · 낱말 수 · 언어 · 앞부분 글
  - '의심' = 말소리가 6초 이상이고 낱말이 10개 이상 (허밍 · 코러스는 대부분 걸러져요 · 최종 판단은 사람이 들어 보고)
DB 에는 아무것도 쓰지 않아요. 결과는 Artifacts 'speech-audit-N' (shard_N.json) · 'speech-audit-report' (표) 로만 남아요.
  사용: python worker/speech_audit.py <shard> <shards>      (조각별 검사)
        python worker/speech_audit.py report <폴더>           (조각 결과를 모아 표 만들기)
"""
import glob
import json
import os
import re
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from vocal_audit import fetch, sb  # noqa: E402  같은 방식으로 음원을 받아요

MAX_SEC = 240           # 곡 앞 4분까지만 들어요 (매장곡은 대부분 2~3분)
SUSPECT_SEC = 6.0       # 말소리 합계가 이만큼 넘고
SUSPECT_WORDS = 10      # 낱말이 이만큼 넘으면 '의심'


def pcm16k(path: str):
    import numpy as np
    r = subprocess.run(['ffmpeg', '-v', 'error', '-i', path, '-t', str(MAX_SEC), '-ac', '1', '-ar', '16000', '-f', 'f32le', '-'],
                       capture_output=True, check=False)
    return np.frombuffer(r.stdout, dtype=np.float32)


_MODEL = None


def model():
    global _MODEL
    if _MODEL is None:
        from faster_whisper import WhisperModel
        _MODEL = WhisperModel(os.environ.get('YARR_WHISPER_MODEL', 'base'), device='cpu', compute_type='int8',
                              cpu_threads=max(1, min(16, os.cpu_count() or 4)), download_root='/opt/whisper')
    return _MODEL


def listen(path: str) -> dict:
    audio = pcm16k(path)
    if audio.size < 16000:
        return {'error': '음원이 비었거나 너무 짧아요'}
    # vad_filter: 말소리 구간만 받아쓰기 (악기 소리를 글자로 지어내는 일이 줄어요)
    segs, info = model().transcribe(audio, language=None, beam_size=1, vad_filter=True,
                                    condition_on_previous_text=False, temperature=0.0)
    talk, words, text = 0.0, 0, []
    for s in segs:
        if (s.no_speech_prob or 0) >= 0.6 or (s.avg_logprob or -9) < -1.0:
            continue
        t = s.text.strip()
        if not re.search(r'\w', t):
            continue
        talk += max(0.0, s.end - s.start)
        words += len(re.findall(r'\w+', t))
        text.append(f'[{int(s.start // 60)}:{int(s.start % 60):02d}] {t}')
    return {'lang': info.language, 'lang_p': round(info.language_probability or 0, 2), 'talk_sec': round(talk, 1),
            'words': words, 'suspect': talk >= SUSPECT_SEC and words >= SUSPECT_WORDS, 'text': ' '.join(text)[:400]}


def scan(shard: int, shards: int) -> None:
    c = sb()
    rows, start = [], 0
    while True:
        part = (c.table('tracks').select('id,title,genre,situation_tags,is_house,audio_url,original_url,created_at')
                .eq('status', 'ACTIVE').eq('is_instrumental', True)
                .order('created_at').range(start, start + 499).execute().data) or []
        rows += part
        if len(part) < 500:
            break
        start += 500
    if os.environ.get('AUDIT_HOUSE_ONLY', 'true') == 'true':
        rows = [r for r in rows if r.get('is_house')]
    only = [t.strip() for t in os.environ.get('AUDIT_ONLY', '').split('|') if t.strip()]
    if only:
        rows = [r for r in rows if r['title'] in only]
    mine = [r for i, r in enumerate(rows) if i % shards == shard]
    print(f"모델 {os.environ.get('YARR_WHISPER_MODEL', 'base')} · 연주곡 {len(rows)}곡 중 이 조각 {len(mine)}곡", flush=True)
    out = []
    for n, r in enumerate(mine, 1):
        t0 = time.time()
        url = r.get('audio_url') or r.get('original_url') or ''
        rec = {'id': r['id'], 'title': r['title'], 'genre': r.get('genre'), 'tags': r.get('situation_tags'),
               'house': r.get('is_house'), 'created_at': r['created_at']}
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, 'a' + (os.path.splitext(url.split('?')[0])[1] or '.mp3'))
            try:
                if not fetch(c, url, src):
                    rec['error'] = 'audio_url 형식 모름'
                else:
                    rec.update(listen(src))
            except Exception as e:  # noqa: BLE001
                rec['error'] = str(e)[:300]
        flag = '⚠️ 의심' if rec.get('suspect') else '·'
        print(f"[{n}/{len(mine)}] {flag} {r['title'][:24]} · 말 {rec.get('talk_sec')}초 {rec.get('words')}낱말 {rec.get('lang')} "
              f"{rec.get('error', '')[:60]} ({time.time() - t0:.0f}s)", flush=True)
        out.append(rec)
    os.makedirs('speech_audit_out', exist_ok=True)
    json.dump(out, open(f'speech_audit_out/shard_{shard}.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


def report(folder: str) -> None:
    rows = []
    for p in sorted(glob.glob(os.path.join(folder, '**', 'shard_*.json'), recursive=True)):
        rows += json.load(open(p, encoding='utf-8'))
    sus = sorted([r for r in rows if r.get('suspect')], key=lambda r: (-r.get('talk_sec', 0), r['title']))
    near = sorted([r for r in rows if not r.get('suspect') and r.get('talk_sec', 0) >= 2], key=lambda r: -r.get('talk_sec', 0))
    err = [r for r in rows if r.get('error')]
    os.makedirs('speech_audit_report', exist_ok=True)
    lines = [f'# 연주곡 말소리 점검 결과', '',
             f'- 검사 {len(rows)}곡 · ⚠️ 의심 {len(sus)}곡 · 애매(말 2초 이상) {len(near)}곡 · 오류 {len(err)}곡', '',
             '## ⚠️ 의심 (들어 보고 비공개 여부 결정)', '', '| 곡 | id | 말 초 | 낱말 | 언어 | 받아 적은 말 (앞부분) |', '|---|---|---|---|---|---|']
    lines += [f"| {r['title']} | {r['id']} | {r.get('talk_sec')} | {r.get('words')} | {r.get('lang')} | {(r.get('text') or '').replace('|', '/')[:160]} |" for r in sus]
    lines += ['', '## 애매 (참고)', '', '| 곡 | id | 말 초 | 낱말 | 언어 | 받아 적은 말 |', '|---|---|---|---|---|---|']
    lines += [f"| {r['title']} | {r['id']} | {r.get('talk_sec')} | {r.get('words')} | {r.get('lang')} | {(r.get('text') or '').replace('|', '/')[:120]} |" for r in near[:200]]
    if err:
        lines += ['', '## 오류', ''] + [f"- {r['title']} ({r['id']}): {r['error'][:120]}" for r in err]
    open('speech_audit_report/report.md', 'w', encoding='utf-8').write('\n'.join(lines) + '\n')
    # 비공개 SQL 에 바로 붙여 넣을 id 목록
    open('speech_audit_report/suspect_ids.txt', 'w', encoding='utf-8').write('\n'.join(r['id'] for r in sus) + '\n')
    print('\n'.join(lines[:40]))


if __name__ == '__main__':
    if sys.argv[1] == 'report':
        report(sys.argv[2])
    else:
        scan(int(sys.argv[1]), int(sys.argv[2]))
