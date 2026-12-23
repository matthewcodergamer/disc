// ==UserScript==
// @name         Snag
// @description  Adds a Save video button to any page with a video.
// @version      1.0.0
// @match        *://*/*
// @exclude      __SITE__/*
// @grant        GM.xmlHttpRequest
// @run-at       document-idle
// @updateURL    __SITE__/snag.user.js
// @downloadURL  __SITE__/snag.user.js
// ==/UserScript==

(() => {
  const SITE = "__SITE__";
  const FILE = /\.(mp4|m4v|mov|webm)(\?|$)|[?&]mime_type=video/i;
  const STREAM = /\.(m3u8|mpd)(\?|$)/i;
  if (location.origin === SITE || innerWidth < 160 || innerHeight < 90) return;

  // Some players sit inside shadow roots, which querySelectorAll doesn't enter.
  function videos(root = document, depth = 0) {
    const found = [...root.querySelectorAll("video")];
    if (depth < 4) for (const el of root.querySelectorAll("*")) if (el.shadowRoot) found.push(...videos(el.shadowRoot, depth + 1));
    return found;
  }

  // The one being watched: playing first, then whichever fills most of the screen.
  function current() {
    let best = null, top = 0;
    for (const v of videos()) {
      const r = v.getBoundingClientRect();
      const seen = Math.max(0, Math.min(r.right, innerWidth) - Math.max(r.left, 0)) * Math.max(0, Math.min(r.bottom, innerHeight) - Math.max(r.top, 0));
      const score = seen * (v.paused ? 1 : 4);
      if (r.width >= 120 && score > top) { best = v; top = score; }
    }
    return best;
  }

  function links(video) {
    const found = [];
    const add = url => { try { url = new URL(url, location.href).href; if (/^https?:/.test(url) && !found.includes(url)) found.push(url); } catch {} };
    // Reddit keeps a ready-made file, with sound, on its player element.
    for (let host = video; host; host = host.parentElement || host.getRootNode().host) {
      const packed = host.getAttribute?.("packaged-media-json");
      if (packed) try { JSON.parse(packed).playbackMp4s.permutations.map(p => p.source).sort((a, b) => b.dimensions.height - a.dimensions.height).forEach(s => add(s.url)); } catch {}
    }
    const direct = [video.currentSrc, video.src, ...[...video.querySelectorAll("source")].map(s => s.src)].filter(u => /^https?:/.test(u || ""));
    direct.forEach(add);
    if (!found.length) {
      performance.getEntriesByType("resource").map(e => e.name).reverse().filter(n => STREAM.test(n) || FILE.test(n)).slice(0, 6).forEach(add);
      document.querySelectorAll("meta[property='og:video'],meta[property='og:video:secure_url'],meta[property='og:video:url']").forEach(m => (FILE.test(m.content) || STREAM.test(m.content)) && add(m.content));
    }
    return found;
  }

  function good(blob) {
    if (!blob || blob.size < 10000 || /^(text|image)\/|json|xml/.test(blob.type)) throw new Error("not a video");
    return blob;
  }

  async function viaPage(url, step) {
    const answer = await fetch(url, { credentials: new URL(url).origin === location.origin ? "include" : "omit" });
    if (!answer.ok) throw new Error(answer.status);
    const all = +answer.headers.get("content-length"), parts = [], reader = answer.body.getReader();
    let got = 0;
    for (let r; !(r = await reader.read()).done;) { parts.push(r.value); got += r.value.length; if (all) step(got / all); }
    return good(new Blob(parts, { type: answer.headers.get("content-type") || "video/mp4" }));
  }

  // Safari lets an extension fetch from other sites, which a page alone can't do.
  function viaExtension(url, step) {
    return new Promise((done, fail) => {
      const stop = () => fail(new Error("refused"));
      GM.xmlHttpRequest({
        method: "GET", url, responseType: "blob", headers: { Referer: location.href },
        onprogress: e => e.total > 0 && step(e.loaded / e.total),
        onload: r => { try { r.status < 300 ? done(good(r.response)) : stop(); } catch (e) { fail(e); } },
        onerror: stop, ontimeout: stop, onabort: stop,
      });
    });
  }

  const box = document.createElement("div");
  box.style.cssText = "all:initial;position:fixed;right:12px;bottom:calc(84px + env(safe-area-inset-bottom));z-index:2147483647;display:none";
  const root = box.attachShadow({ mode: "closed" });
  root.innerHTML = `<style>
    div{display:flex;border-radius:8px;overflow:hidden;box-shadow:0 0 0 2px #1A1ACB}
    button{all:unset;box-sizing:border-box;font:700 16px/1 -apple-system,system-ui,sans-serif;height:48px;color:#0A0A55;background:#F5DC1E;cursor:pointer;-webkit-tap-highlight-color:transparent}
    #go{padding:0 16px;min-width:112px;text-align:center}
    #hide{width:44px;text-align:center;background:#1A1ACB;color:#fff;font-size:20px;font-weight:500}
    button:active{background:#fff;color:#0A0A55}
    button:focus-visible{outline:3px solid #fff;outline-offset:-5px}
  </style><div><button id="go">Save video</button><button id="hide" aria-label="Hide the Save video button">×</button></div>`;
  const go = root.getElementById("go");
  let state = "idle", file = null, last = "", hidden = false;

  const say = (text, next) => { go.textContent = text; state = next; };

  async function save() {
    const video = current(), found = video ? links(video) : [];
    if (!found.length) return say("Try in Snag", "snag");
    say("Starting", "busy");
    const files = found.filter(u => !STREAM.test(u)), step = part => { go.textContent = Math.min(99, Math.floor(part * 100)) + "%"; };
    for (const url of files) for (const way of [viaPage, viaExtension]) {
      try {
        const blob = await way(url, step);
        const type = /^video\//.test(blob.type) ? blob.type.split(";")[0] : "video/mp4";
        const name = (document.title.replace(/[\\/:*?"<>|\s]+/g, " ").trim().slice(0, 80) || "Video") + (type === "video/webm" ? ".webm" : type === "video/quicktime" ? ".mov" : ".mp4");
        file = new File([blob], name, { type });
        return say(navigator.canShare?.({ files: [file] }) ? "Save to Photos" : "Save to Files", "ready");
      } catch {}
    }
    // Streams come in hundreds of pieces, and Snag joins them into one file.
    last = found.find(u => STREAM.test(u)) || "";
    say("Try in Snag", "snag");
  }

  async function keep() {
    if (navigator.canShare?.({ files: [file] })) {
      try { await navigator.share({ files: [file] }); return say("Save video", "idle"); }
      catch (e) { if (e.name === "AbortError") return; }
    }
    const a = document.createElement("a");
    a.href = URL.createObjectURL(file); a.download = file.name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 60000);
    say("Save video", "idle");
  }

  go.onclick = () => {
    if (state === "idle") save();
    else if (state === "ready") keep();
    else if (state === "snag") { window.open(SITE + "/#" + encodeURIComponent(last || location.href), "_blank"); say("Save video", "idle"); }
  };
  root.getElementById("hide").onclick = () => { hidden = true; box.style.display = "none"; };

  // Feeds swap videos as you scroll, so a finished save belongs to the video it came from.
  let watched = null;
  function look() {
    if (hidden || document.hidden) return;
    let video = current();
    // YouTube gives the page no file to save, so a button there would only disappoint.
    if (video && /(^|\.)youtube(-nocookie)?\.com$/.test(location.hostname) && !links(video).length) video = null;
    const src = video && (video.currentSrc || video.src);
    if (video && src !== watched && state !== "busy") { watched = src; file = null; last = ""; say("Save video", "idle"); }
    if (video && !box.isConnected) document.documentElement.append(box);
    box.style.display = video || state === "busy" || state === "ready" ? "block" : "none";
  }
  addEventListener("play", look, true);
  setInterval(look, 1500);
  look();
})();
