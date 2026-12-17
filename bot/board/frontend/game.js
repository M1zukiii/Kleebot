import { DiscordSDK } from "/sdk.js";

const $ = (id) => document.getElementById(id);
const board = $("squares");
const cells = new Map();
const pieces = "pnbrqk";
const names = "兵马象车后王";
let session, game, selected, hint, drag;
let busy = false;
let polling = false;
let suppressClick = false;

function network(online, text) {
  $("network").textContent = text || (online ? "已连接" : "重新连接中");
  $("network").classList.toggle("online", online);
}

async function request(path, data) {
  const headers = {};
  if (session) headers["X-Chess-Session"] = session;
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 15000);
  try {
    const options = { headers, signal: controller.signal, cache: "no-store" };
    if (data) {
      options.method = "POST";
      headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(data);
    }
    const response = await fetch("/api/" + path, options);
    const result = await response.json();
    if (!response.ok) {
      const error = new Error(result.error || "棋盘暂时无法连接。");
      error.status = response.status;
      throw error;
    }
    return result;
  } finally {
    clearTimeout(timeout);
  }
}

function createGrid() {
  const files = game.white ? "abcdefgh" : "hgfedcba";
  const ranks = game.white ? "87654321" : "12345678";
  for (const [row, rank] of [...ranks].entries()) {
    for (const [col, file] of [...files].entries()) {
      const sq = file + rank;
      const cell = document.createElement("button");
      cell.className = "square" + ((row + col) % 2 ? " dark" : "");
      if (!col) cell.dataset.rank = rank;
      if (row === 7) cell.dataset.file = file;
      cell.dataset.sq = sq;
      cell.append(document.createElement("i"));
      cells.set(sq, cell);
      board.appendChild(cell);
    }
  }
}

function paint() {
  const targets = game.legal.filter(m => m.startsWith(selected || "!")).map(m => m.slice(2, 4));
  for (const [sq, cell] of cells) {
    const symbol = game.pieces[sq];
    const isTarget = targets.includes(sq);
    cell.classList.toggle("occupied", !!symbol);
    cell.classList.toggle("last", [game.last.slice(0, 2), game.last.slice(2, 4)].includes(sq));
    cell.classList.toggle("selected", selected === sq);
    cell.classList.toggle("target", isTarget);
    cell.classList.toggle("check", game.check === sq);
    cell.classList.toggle("focus", !!hint && [hint.slice(0, 2), hint.slice(2, 4)].includes(sq));
    cell.setAttribute("aria-pressed", String(selected === sq));
    let label = sq;
    if (symbol) {
      const index = pieces.indexOf(symbol.toLowerCase());
      const white = symbol === symbol.toUpperCase();
      let piece = cell.querySelector(".piece");
      if (!piece) {
        piece = document.createElement("span");
        piece.className = "piece";
        cell.appendChild(piece);
      }
      piece.style.backgroundPosition = index * 20 + "% " + (white ? 0 : 100) + "%";
      label += (white ? " 白" : " 黑") + names[index];
    } else {
      cell.querySelector(".piece")?.remove();
    }
    cell.setAttribute("aria-label", label + (isTarget ? " 可落子" : ""));
  }
}

function updateHistory() {
  const history = $("history");
  history.replaceChildren();
  $("count").textContent = game.history.length + " 步";
  for (let i = 0; i < game.history.length; i += 2) {
    const line = document.createElement("div");
    const latest = game.history.length - 1;
    [i / 2 + 1 + ".", game.history[i], game.history[i+1] || "…"].forEach((label, col) => {
      const cell = document.createElement("span");
      cell.textContent = label;
      if (col && i + col - 1 === latest) cell.className = "latest";
      line.appendChild(cell);
    });
    history.appendChild(line);
  }
  if (!game.history.length) {
    const p = document.createElement("p");
    p.textContent = "走出第一步后，这里会记录双方的着法。";
    history.appendChild(p);
  }
  history.scrollTop = history.scrollHeight;
}

function render(data) {
  if (data.unchanged || (game && data.revision < game.revision)) return;
  const changed = game?.revision !== data.revision;
  if (changed) {
    finishDrag();
    $("dialog").close();
    selected = hint = "";
  }
  game = data;
  if (!cells.size) createGrid();
  $("loading").hidden = true;
  $("game").hidden = false;
  const playing = game.status === "playing";
  const myTurn = !!game.legal.length;
  const canUndo = game.bot && game.last && (playing || game.status === "finished");
  for (const id of ["top", "bottom"]) {
    const self = id === "bottom";
    const white = self === game.white;
    const player = $(id);
    player.classList.toggle("active", playing && (game.turn === "white") === white);
    player.classList.toggle("white", white);
    player.querySelector("strong").textContent = self ? "你" : game.bot ? "Klee" : "群友";
    player.querySelector("small").textContent = (white ? "执白" : "执黑") + (!self && game.bot ? " · " + game.level : "");
  }
  $("round").textContent = (game.bot ? "陪练" : "友谊赛") + "  /  第 " + (1 + Math.floor(game.history.length / 2)) + " 回合";
  $("turn").textContent = playing
    ? (myTurn ? "轮到你了" : "等待对方") + (game.check ? " · 将军" : "")
    : ({"1-0":"白方胜", "0-1":"黑方胜", "1/2-1/2":"和棋"})[game.result];
  $("note").textContent = !playing ? game.reason + " · " + game.result
    : game.draw === "theirs" ? "对方提出和棋，继续走棋即为拒绝。"
    : myTurn ? "点选棋子和落点，也可以直接拖动。" : "对方走完后，棋盘会自动更新。";
  $("hint").hidden = !game.bot || !playing;
  $("hint").disabled = !myTurn;
  $("undo").hidden = !game.bot || (!playing && !canUndo);
  $("undo").disabled = !canUndo;
  $("draw").hidden = game.bot || !playing;
  $("draw").querySelector("span").textContent = game.draw === "theirs" ? "同意和棋" : game.draw ? "撤回提和" : "提和";
  $("resign").hidden = !playing;
  if (data.hint) {
    hint = data.hint;
    selected = hint.slice(0, 2);
    $("note").textContent = "试试 " + selected + " → " + hint.slice(2, 4)
      + (hint.length === 5 ? " 升" + names[pieces.indexOf(hint[4])] : "") + "，看看对方会怎么应对。";
  }
  paint();
  if (changed) updateHistory();
}

async function poll() {
  if (polling || busy || !session || document.hidden) return;
  polling = true;
  try {
    const data = await request("state?after=" + game.revision);
    if (!busy && !data.unchanged && data.revision > game.revision) render(data);
    network(true);
  } catch (error) {
    if (error.status === 401) disconnected(error.message);
    else network(false);
  } finally {
    polling = false;
  }
}

async function act(action, move = "") {
  if (busy) return;
  busy = true;
  $("note").textContent = game.bot && action === "move" ? "Klee 正在想下一步…" : "正在确认…";
  try {
    render(await request("action", { action, move, revision: game.revision }));
    network(true);
  } catch (error) {
    if (error.status === 401) disconnected(error.message);
    else $("note").textContent = error.status ? error.message : "连接中断，正在同步棋局。";
  } finally {
    busy = false;
    poll();
  }
}

function ask(title, options) {
  $("question").textContent = title;
  $("options").replaceChildren();
  for (const [name, callback] of options) {
    const button = document.createElement("button");
    button.textContent = name;
    button.onclick = () => { $("dialog").close(); callback(); };
    $("options").appendChild(button);
  }
  $("dialog").showModal();
}

function choose(sq) {
  if (!sq || busy || !game.legal.length) return;
  const moves = game.legal.filter(m => m.startsWith(selected + sq));
  if (moves.length === 1 && selected) return act("move", moves[0]);
  if (moves.length && selected) {
    return ask("兵升变为", moves.map(m => [names[pieces.indexOf(m[4])], () => act("move", m)]));
  }
  hint = "";
  selected = selected !== sq && game.legal.some(m => m.startsWith(sq)) ? sq : "";
  paint();
}

function finishDrag() {
  if (drag) {
    drag.cell.classList.remove("dragging");
    drag.ghost?.remove();
    drag = null;
  }
}

board.onclick = (event) => {
  if (!suppressClick || event.detail === 0) choose(event.target.closest(".square")?.dataset.sq);
};
board.onpointerdown = (event) => {
  if (busy || !event.isPrimary || event.button !== 0) return;
  suppressClick = false;
  const cell = event.target.closest(".square");
  if (cell && game.legal.some(m => m.startsWith(cell.dataset.sq))) {
    drag = { cell, x: event.clientX, y: event.clientY, id: event.pointerId };
    cell.setPointerCapture(event.pointerId);
  }
};
board.onpointermove = (event) => {
  if (!drag || event.pointerId !== drag.id) return;
  if (!drag.ghost) {
    if (Math.hypot(event.clientX - drag.x, event.clientY - drag.y) < 7) return;
    suppressClick = true;
    selected = drag.cell.dataset.sq;
    hint = "";
    paint();
    drag.ghost = drag.cell.querySelector(".piece").cloneNode();
    drag.ghost.classList.add("ghost");
    drag.ghost.style.width = drag.ghost.style.height = drag.cell.offsetWidth + "px";
    drag.cell.classList.add("dragging");
    document.body.appendChild(drag.ghost);
  }
  drag.ghost.style.left = event.clientX + "px";
  drag.ghost.style.top = event.clientY + "px";
};
board.onpointerup = (event) => {
  if (!drag || event.pointerId !== drag.id) return;
  const moved = !!drag.ghost;
  finishDrag();
  if (moved) choose(document.elementFromPoint(event.clientX, event.clientY)?.closest(".square")?.dataset.sq);
};
board.onpointercancel = finishDrag;
$("hint").onclick = () => act("hint");
$("undo").onclick = () => act("undo");
$("draw").onclick = () => ask($("draw").innerText + "？", [["确认", () => act("draw")]]);
$("resign").onclick = () => ask("确定认输吗？", [["确认认输", () => act("resign")]]);
$("back").onclick = () => $("dialog").close();
$("retry").onclick = () => location.reload();

function disconnected(message) {
  session = "";
  network(false, "未连接");
  $("dialog").close();
  $("game").hidden = true;
  $("loading").hidden = false;
  $("loading").querySelector("h1").textContent = "暂时没能连接棋局";
  $("explanation").textContent = message;
  $("retry").hidden = false;
}

async function connect() {
  const { clientId } = await request("config");
  const sdk = new DiscordSDK(clientId);
  await sdk.ready();
  const { code } = await sdk.commands.authorize({
    client_id: clientId, response_type: "code", state: crypto.randomUUID(), prompt: "none", scope: ["identify"]
  });
  const auth = await request("session", { code, channel: sdk.channelId });
  if (!await sdk.commands.authenticate({ access_token: auth.access })) throw new Error();
  session = auth.session;
  render(await request("state"));
  network(true);
  setInterval(poll, 2200);
  document.addEventListener("visibilitychange", poll);
}
connect().catch(error => disconnected(error.status ? error.message : "请在 Discord 里从对局消息重新打开棋盘。"));
