const $ = (id) => document.getElementById(id);
let episodes = [];
let open = null; // the episode in the player, or "live"
let liveRetry;

async function api(path, options = {}) {
  const headers = { "X-BarkWatch": "1", "Content-Type": "application/json" };
  const response = await fetch(`api/${path}`, { ...options, headers });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.detail || `The server answered ${response.status}`);
  }
  return response.status === 204 ? null : response.json();
}

const time = (e) =>
  new Date(e.started_at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
const day = (e) =>
  new Date(e.started_at).toLocaleDateString([], { weekday: "long", month: "short", day: "numeric" });

function length(seconds) {
  const s = Math.max(1, Math.round(seconds));
  if (s < 60) return `${s} s`;
  return s % 60 && s < 600 ? `${Math.floor(s / 60)} min ${s % 60} s` : `${Math.round(s / 60)} min`;
}

function summary(e) {
  if (e.status === "recording") return "Barking now";
  if (e.status === "processing") return "Saving the clip…";
  if (e.status === "failed") return "Clip could not be saved";
  const bursts = e.barks === 1 ? "1 burst" : `${e.barks} bursts`;
  return `${length(e.duration)}, ${bursts}${e.label === "false_alarm" ? ", false alarm" : ""}`;
}

function element(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

function card(e) {
  const picture = element("span", { className: "picture" });
  if (e.status === "ready") {
    const src = `api/episodes/${e.id}/thumbnail.jpg`;
    picture.append(element("img", { src, alt: "", loading: "lazy" }));
  }
  const text = element(
    "span",
    { className: "text" },
    element("b", { textContent: time(e) }),
    element("span", { className: "meta", textContent: summary(e) }),
  );
  const button = element("button", { className: "card" }, picture, text);
  button.disabled = e.status === "recording" || e.status === "processing";
  button.onclick = () => show(e);
  return button;
}

function render() {
  const days = [...new Set(episodes.map(day))];
  const chosen = days.includes($("day").value) ? $("day").value : "";
  $("day").replaceChildren(new Option("all days", ""), ...days.map((d) => new Option(d, d)));
  $("day").value = chosen;
  const shown = episodes.filter((e) => !chosen || day(e) === chosen);
  $("total").textContent = shown.length === 1 ? "1 episode" : `${shown.length} episodes`;
  const groups = days
    .filter((d) => !chosen || d === chosen)
    .flatMap((d) => [
      element("h2", { className: "day", textContent: d }),
      element("div", { className: "grid" }, ...shown.filter((e) => day(e) === d).map(card)),
    ]);
  const empty = element("p", { className: "empty", textContent: "No barking recorded yet." });
  $("list").replaceChildren(...(groups.length ? groups : [empty]));
}

function showStatus({ listening, last_seen }) {
  $("status").classList.toggle("off", !listening);
  $("live").disabled = !listening;
  const seen = last_seen && new Date(last_seen).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  $("status").textContent = listening ? "Listening" : seen ? `Not listening since ${seen}` : "Not started yet";
}

let last = "";
async function refresh() {
  try {
    const [status, list] = await Promise.all([api("status"), api("episodes")]);
    showStatus(status);
    if (JSON.stringify(list) === last) return;
    last = JSON.stringify(list);
    episodes = list;
    render();
  } catch {
    $("status").classList.add("off");
    $("status").textContent = "Cannot reach the detector";
  }
}

function show(e) {
  open = e;
  const ready = e.status === "ready";
  $("title").textContent = `${day(e)}, ${time(e)}`;
  $("detail").textContent = summary(e);
  $("actions").hidden = false;
  $("false").hidden = !ready;
  $("false").setAttribute("aria-pressed", e.label === "false_alarm");
  $("video").hidden = !ready;
  if (ready) $("video").src = `api/episodes/${e.id}/clip.mp4`;
  if (!$("player").open) $("player").showModal();
  if (ready) $("video").play().catch(() => {});
}

function showLive() {
  open = "live";
  $("title").textContent = "Live";
  $("detail").textContent = "A few seconds behind.";
  $("actions").hidden = true;
  $("video").hidden = false;
  if (!$("player").open) $("player").showModal();
  if (!$("video").canPlayType("application/vnd.apple.mpegurl")) {
    $("detail").textContent = "This browser cannot play the live view. Use Safari.";
    return;
  }
  $("video").src = "api/live.m3u8";
  $("video").play().catch(() => {});
}

$("video").onerror = () => {
  if (open === "live") {
    $("detail").textContent = "Reconnecting…";
    clearTimeout(liveRetry);
    liveRetry = setTimeout(() => open === "live" && showLive(), 4000);
  } else if (open) {
    $("detail").textContent = "The clip could not be played.";
  }
};
$("player").onclose = () => {
  open = null;
  clearTimeout(liveRetry);
  $("video").removeAttribute("src");
  $("video").load();
  if (location.hash) history.replaceState(null, "", location.pathname);
};
$("close").onclick = () => $("player").close();
$("live").onclick = showLive;
$("day").onchange = render;

$("false").onclick = async () => {
  const e = open;
  const label = e.label === "false_alarm" ? null : "false_alarm";
  try {
    Object.assign(e, await api(`episodes/${e.id}/label`, { method: "PUT", body: JSON.stringify({ label }) }));
    $("false").setAttribute("aria-pressed", e.label === "false_alarm");
    $("detail").textContent = summary(e);
    render();
  } catch (error) {
    $("detail").textContent = error.message;
  }
};
$("delete").onclick = async () => {
  if (!confirm("Delete this clip everywhere? This cannot be undone.")) return;
  try {
    await api(`episodes/${open.id}`, { method: "DELETE" });
    $("player").close();
    await refresh();
  } catch (error) {
    $("detail").textContent = error.message;
  }
};

function followLink() {
  const e = episodes.find((e) => e.id === location.hash.slice(1));
  if (e && ["ready", "failed"].includes(e.status)) show(e);
  else if (e && !$("live").disabled) showLive(); // still barking: show the camera
}

// On an iPhone this only exists once the app is on the home screen.
async function setUpAlerts() {
  if (!("serviceWorker" in navigator)) return;
  const worker = await navigator.serviceWorker.register("sw.js");
  navigator.serviceWorker.onmessage = async ({ data }) => {
    await refresh();
    location.hash = data.hash;
    followLink();
  };
  const { key } = await api("push");
  if (!key || !worker.pushManager) return;
  let subscription = await worker.pushManager.getSubscription();
  // Repeat it on each start, in case the detector lost its data.
  if (subscription) await api("push", { method: "PUT", body: JSON.stringify(subscription) });
  const label = () => ($("alerts").textContent = subscription ? "Turn alerts off" : "Turn alerts on");
  label();
  $("alerts").hidden = false;
  $("alerts").onclick = async () => {
    $("alerts").disabled = true;
    try {
      if (subscription) {
        await api("push", { method: "DELETE", body: JSON.stringify(subscription) });
        await subscription.unsubscribe();
        subscription = null;
      } else {
        const options = { userVisibleOnly: true, applicationServerKey: key };
        subscription = await worker.pushManager.subscribe(options);
        await api("push", { method: "PUT", body: JSON.stringify(subscription) });
      }
    } catch (error) {
      alert(`Alerts could not be changed: ${error.message}`);
    }
    label();
    $("alerts").disabled = false;
  };
}

await refresh();
followLink();
setUpAlerts().catch(console.error);
window.addEventListener("hashchange", followLink);
document.addEventListener("visibilitychange", () => document.hidden || refresh());
setInterval(() => document.hidden || refresh(), 10000);
