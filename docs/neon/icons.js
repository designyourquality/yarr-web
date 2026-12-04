// YARR 네온 아이콘 세트 (2026-12-05) · 웹 공용 · 선 굵기 2 · 끝 둥글게 · 색은 currentColor
// 쓰는 법: import { NI, ni, GENRE_ART } from '/neon/icons.js'
//   ni('story')            → <svg class="ni"> 문자열 (네온 빛은 neon.css 의 .ni)
//   ni('story', 'ni lg')   → 크기 · 빛 세기 바꾸기
// 앱(Flutter)은 lib/widgets/neon_icon.dart 가 같은 이름으로 짝을 맞춰요.

const P = {
  // 만들기 방법
  story: 'M4 5h16v11H9l-5 4z M8 9h8 M8 12.5h5',
  lyrics: 'M4 20l4-1 11-11-3-3L5 16z M14 7l3 3',
  photo: 'M3 8a2 2 0 0 1 2-2h2l1.5-2h7L17 6h2a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z M12 9.5a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7z',
  gift: 'M4 10h16v10H4z M3 7h18v3H3z M12 7v13 M12 7c-2-4-6-3-5 0 M12 7c2-4 6-3 5 0',
  // 모드 · 목소리 · 악기
  piano: 'M3 5h18v14H3z M8 5v8 M13 5v8 M18 5v8 M8 13v6 M13 13v6 M18 13v6',
  mic: 'M12 3a3 3 0 0 0-3 3v5a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3z M5 11a7 7 0 0 0 14 0 M12 18v3',
  voice: 'M3 12h2 M7 8v8 M11 5v14 M15 9v6 M19 11v2',
  genre: 'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M17.5 14v7 M14 17.5h7',
  sliders: 'M4 6h10 M18 6h2 M4 12h4 M12 12h8 M4 18h12 M16 4v4 M10 10v4 M18 16v4',
  flow: 'M3 17c3 0 4-10 8-10s5 10 10 10',
  tempo: 'M12 5a8 8 0 1 0 0 16 8 8 0 1 0 0-16z M12 9v4l3 2 M10 2h4',
  length: 'M3 12h18 M3 8v8 M21 8v8 M7 12l-2 0 M17 12h2',
  start: 'M5 4v16 M9 6l10 6-10 6z',
  deco: 'M12 2l2.4 6.6L21 11l-6.6 2.4L12 20l-2.4-6.6L3 11l6.6-2.4z',
  sparkle: 'M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z M19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8z',
  keys: 'M3 6h18v12H3z M7 6v7 M11 6v7 M15 6v7 M19 6v7',
  scissors: 'M6 9a3 3 0 1 0 0-6 3 3 0 0 0 0 6z M6 21a3 3 0 1 0 0-6 3 3 0 0 0 0 6z M8.5 7.5L20 18 M8.5 16.5L20 6',
  note: 'M9 18V5l11-2v13 M6 21a3 3 0 1 0 0-6 3 3 0 0 0 0 6z M17 19a3 3 0 1 0 0-6 3 3 0 0 0 0 6z',
  // 차트 · 스테이션 · 매장
  chart: 'M4 20V10 M10 20V4 M16 20v-7 M22 20H2',
  station: 'M5 9a10 10 0 0 1 14 0 M8 12a6 6 0 0 1 8 0 M12 15v6 M12 15a1 1 0 1 0 0-.01',
  store: 'M4 9l1.5-5h13L20 9 M4 9h16v11H4z M4 9a2.7 2.7 0 0 0 5.3 0 2.7 2.7 0 0 0 5.4 0 2.7 2.7 0 0 0 5.3 0 M10 20v-5h4v5',
  home: 'M3 11l9-7 9 7 M5 10v10h14V10',
  plus: 'M12 5v14 M5 12h14',
  play: 'M8 5.5v13l11-6.5z',
  pause: 'M8 5h3v14H8z M13 5h3v14h-3z',
  headphones: 'M4 15v-3a8 8 0 0 1 16 0v3 M3 14h4v6H3z M17 14h4v6h-4z',
  more: 'M5 12h.01 M12 12h.01 M19 12h.01',
  report: 'M5 21V4 M5 4h11l-2 4 2 4H5',
  embed: 'M8 8l-5 4 5 4 M16 8l5 4-5 4 M14 5l-4 14',
  share: 'M12 15V3 M7 8l5-5 5 5 M5 13v6a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-6',
  fire: 'M12 3c1 4 5 5 5 10a5 5 0 0 1-10 0c0-3 2-4 2-6 1 1 2 2 2 3 1-2 1-4 1-7z',
  up: 'M12 19V5 M6 11l6-6 6 6',
  down: 'M12 5v14 M6 13l6 6 6-6',
  newbadge: 'M4 7h16v10H4z M7 14v-4l3 4v-4 M13 10h-1.5v4H13 M11.5 12H13 M15 10l.8 4 .7-2.5.7 2.5.8-4',
  clock: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z M12 7v5l3 2',
  shield: 'M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z M9 12l2 2 4-4',
  ai: 'M4 4h16v16H4z M8 15l2-6 2 6 M8.7 13h2.6 M15 9v6',
  check: 'M5 12l5 5L20 7',
  close: 'M6 6l12 12 M18 6L6 18',
  chevron: 'M9 6l6 6-6 6',
  wifi_off: 'M2 2l20 20 M8.5 16.5a5 5 0 0 1 7 0 M5 12.5a10 10 0 0 1 5-2.7 M19 12.5a10 10 0 0 0-2.6-1.8 M12 20h.01',
  cup: 'M4 8h12v6a5 5 0 0 1-5 5H9a5 5 0 0 1-5-5z M16 10h2a2 2 0 0 1 0 4h-2 M8 3v2 M12 3v2',
  bag: 'M5 8h14l-1 12H6z M9 8V6a3 3 0 0 1 6 0v2',
  leaf: 'M5 19C5 10 11 5 20 4c-1 9-6 15-15 15z M5 19l7-7',
  wine: 'M7 3h10l-1 6a4 4 0 0 1-8 0z M12 13v7 M8 20h8',
  bolt: 'M13 2L4 14h7l-1 8 9-12h-7z',
  sun: 'M12 16a4 4 0 1 0 0-8 4 4 0 0 0 0 8z M12 2v2 M12 20v2 M4.9 4.9l1.4 1.4 M17.7 17.7l1.4 1.4 M2 12h2 M20 12h2 M4.9 19.1l1.4-1.4 M17.7 6.3l1.4-1.4',
  dice: 'M4 4h16v16H4z M8.5 8.5h.01 M15.5 15.5h.01 M12 12h.01 M15.5 8.5h.01 M8.5 15.5h.01',
  trash: 'M4 7h16 M9 7V4h6v3 M6 7l1 13h10l1-13',
  skip: 'M5 5l10 7-10 7z M19 5v14',
};
// 채워서 그리는 것 (재생 · 일시정지 · 반짝)
const FILL = new Set(['play', 'pause', 'deco']);

export const NI = P;
/** 아이콘 하나를 <svg> 문자열로 · cls 는 neon.css 의 크기 · 빛 클래스 */
export function ni(name, cls = 'ni') {
  const d = P[name]; if (!d) return '';
  const fill = FILL.has(name);
  return `<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true" fill="${fill ? 'currentColor' : 'none'}" stroke="${fill ? 'none' : 'currentColor'}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="${d}"/></svg>`;
}

/** 장르 네온 그림 (스타일 A 확정 · 2026-12-04) · 없는 장르는 null → 칩으로 보여요 */
const ART = ['kballad', 'kpop', 'rnb', 'hiphop', 'acoustic', 'citypop', 'rock', 'jazz'];
const base = new URL('.', import.meta.url).href;
export const GENRE_ART = Object.fromEntries(ART.map((k) => [k, `${base}genre/${k}.svg`]));
/** 스튜디오 첫 화면 장르 카드 순서 (인기 8개) */
export const GENRE_TOP = ART;
