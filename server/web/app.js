"use strict";

const REFRESH_MS = 5000;
const songsEl = document.getElementById("songs");
const entriesEl = document.getElementById("entries");
const statusEl = document.getElementById("status");

let songs = [];
// 選到的歌放在網址的 # 後面，重新整理或分享連結時會停在同一首
let selected = decodeHash();
let timer;
let latestRefresh = 0;

function decodeHash() {
  try {
    return decodeURIComponent(location.hash.slice(1));
  } catch {
    return "";
  }
}

async function getJson(url) {
  const res = await fetch(url, { signal: AbortSignal.timeout(8000) });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

// 名稱來自玩家的輸入，一律用 textContent，不用 innerHTML
function element(tag, className, text) {
  const el = document.createElement(tag);
  el.className = className;
  el.textContent = text;
  return el;
}

function renderSongs(next) {
  if (next.join("\n") !== songs.join("\n")) {
    songs = next;
    songsEl.replaceChildren(...songs.map((song) => {
      const button = element("button", "", song);
      button.type = "button";
      button.addEventListener("click", () => {
        selected = song;
        history.replaceState(null, "", `#${encodeURIComponent(song)}`);
        refresh();
      });
      return button;
    }));
  }
  for (const button of songsEl.children) {
    button.setAttribute("aria-pressed", String(button.textContent === selected));
  }
}

function renderEntries(entries) {
  entriesEl.replaceChildren(...entries.map((entry, i) => {
    const stars = "★".repeat(entry.stars) + "☆".repeat(3 - entry.stars);
    const hitRate = `${(entry.hit_rate * 100).toFixed(1)}%`;
    const player = document.createElement("div");
    player.append(
      element("div", "name", entry.username),
      element("div", "detail", `${stars}　命中率 ${hitRate}　最大 combo ${entry.max_combo}`),
    );
    const row = document.createElement("li");
    row.append(
      element("span", "rank", String(i + 1)),
      player,
      element("span", "score", entry.score.toLocaleString("en-US")),
    );
    return row;
  }));
}

async function refresh() {
  clearTimeout(timer);
  const current = ++latestRefresh;
  try {
    const { songs: next } = await getJson("/api/songs");
    if (current !== latestRefresh) return;
    if (!next.includes(selected)) selected = next[0] ?? "";
    renderSongs(next);

    const entries = selected
      ? (await getJson(`/api/leaderboard?song=${encodeURIComponent(selected)}`)).entries
      : [];
    if (current !== latestRefresh) return; // 等待期間又選了另一首
    renderEntries(entries);
    statusEl.textContent = entries.length ? "" : "還沒有成績。登入後玩完一首歌，成績就會出現在這裡。";
  } catch {
    if (current !== latestRefresh) return;
    statusEl.textContent = "連不到排行榜伺服器，會自動重試。";
  }
  timer = setTimeout(refresh, REFRESH_MS);
}

refresh();
