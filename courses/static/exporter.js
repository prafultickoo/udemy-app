(async () => {
  /* Runs on udemy.com in Praful's own logged-in browser (dragged to the bookmarks bar from Settings).
     Reads course outlines, captions and article text for the courses he ticks, then saves
     udemy-export-N.json files to upload in the Courses app. Never touches video.
     Approach to the Udemy endpoints learnt from TOA-Anakin/udemy-transcript-downloader and
     withLinda/Udemy-closed-caption-extractor (no code copied). */
  const HAVE = new Set(__HAVE__);
  const PER_FILE = 10;
  const PAUSE_MS = 350;
  if (!/(^|\.)udemy\.com$/.test(location.hostname)) { alert("Open udemy.com (logged in) first, then click this bookmark again."); return; }
  if (document.getElementById("pt-exporter")) return;

  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const api = async path => {
    const r = await fetch("/api-2.0/" + path, { credentials: "include", headers: { Accept: "application/json" } });
    if (r.status === 401 || r.status === 403) throw new Error("Udemy says you're not logged in. Log in and try again.");
    if (!r.ok) throw new Error("Udemy returned " + r.status);
    return r.json();
  };
  const nextPath = url => url ? url.split("/api-2.0/")[1] : null;

  const box = document.createElement("div");
  box.id = "pt-exporter";
  box.style.cssText = "position:fixed;z-index:2147483647;top:16px;right:16px;width:380px;max-height:80vh;display:flex;flex-direction:column;background:#fff;color:#1c1d1f;border:1px solid #d1d7dc;border-radius:12px;box-shadow:0 8px 30px rgba(0,0,0,.25);font:14px/1.4 system-ui,sans-serif";
  box.innerHTML = '<div style="padding:14px 16px;border-bottom:1px solid #eee;display:flex;justify-content:space-between;align-items:center"><b>Export to Courses app</b><button id="pt-x" style="border:0;background:none;font-size:20px;cursor:pointer">×</button></div><div id="pt-body" style="padding:12px 16px;overflow:auto;flex:1;white-space:pre-wrap">Reading your course list…</div><div id="pt-foot" style="padding:12px 16px;border-top:1px solid #eee"></div>';
  document.body.appendChild(box);
  const body = box.querySelector("#pt-body"), foot = box.querySelector("#pt-foot");
  let stop = false;
  box.querySelector("#pt-x").onclick = () => { stop = true; box.remove(); };
  const say = t => { body.textContent = t; };

  try {
    const courses = [];
    const FIELDS = "&fields[course]=id,title,url,image_240x135,enrollment_time,last_accessed_time";
    const seen = new Set();
    /* normal list plus archived courses (Udemy hides archived ones from the normal list) */
    for (const start of ["users/me/subscribed-courses/?page_size=100" + FIELDS,
                         "users/me/subscribed-courses/?page_size=100&is_archived=true" + FIELDS]) {
      let p = start;
      try {
        while (p) {
          const d = await api(p);
          for (const c of d.results) if (!seen.has(c.id)) { seen.add(c.id); courses.push(c); }
          p = nextPath(d.next); await sleep(PAUSE_MS);
        }
      } catch (e) { if (start.includes("is_archived")) break; throw e; }  /* archived list is a bonus; never fail on it */
    }
    if (!courses.length) { say("No courses found on this Udemy account."); return; }
    /* newest purchases first when Udemy gives enrolment dates, otherwise A to Z */
    const when = c => Date.parse(c.enrollment_time || "") || 0;
    courses.sort((a, b) => (when(b) - when(a)) || a.title.localeCompare(b.title));
    const fmt = t => t ? new Date(t).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "";

    const here = location.pathname.match(/^\/course\/([^/]+)\//);
    body.innerHTML = '<div style="margin-bottom:8px;color:#555">' + courses.length + ' courses found on your Udemy account' +
      (courses.some(when) ? ", newest first" : "") + '. Courses already in the app are unticked.</div>' +
      '<input id="pt-find" type="search" placeholder="Search your courses…" style="width:100%;box-sizing:border-box;padding:8px;margin-bottom:8px;border:1px solid #d1d7dc;border-radius:6px;font:inherit">' +
      '<label style="display:block;margin-bottom:8px"><input type="checkbox" id="pt-all"> <b>Select all shown</b></label>' +
      courses.map(c => {
        const on = here ? c.url === "/course/" + here[1] + "/" : false;
        return '<label data-t="' + c.title.toLowerCase().replace(/"/g, "&quot;") + '" style="display:flex;gap:8px;padding:4px 0"><input type="checkbox" data-id="' + c.id + '"' + (on ? " checked" : "") + '><span>' +
          c.title.replace(/</g, "&lt;") + (HAVE.has(c.id) ? ' <small style="color:#888">(in app)</small>' : "") +
          (c.enrollment_time ? '<br><small style="color:#888">bought ' + fmt(c.enrollment_time) + "</small>" : "") + "</span></label>";
      }).join("");
    foot.innerHTML = '<button id="pt-go" style="width:100%;padding:10px;border:0;border-radius:8px;background:#5624d0;color:#fff;font-weight:600;cursor:pointer">Export ticked courses</button>';
    const rows = () => [...body.querySelectorAll("label[data-t]")];
    body.querySelector("#pt-find").oninput = e => { const f = e.target.value.toLowerCase(); rows().forEach(l => { l.style.display = l.dataset.t.includes(f) ? "flex" : "none"; }); };
    body.querySelector("#pt-all").onchange = e => rows().filter(l => l.style.display !== "none").forEach(l => { l.querySelector("input").checked = e.target.checked; });
    await new Promise(r => { foot.querySelector("#pt-go").onclick = r; });

    const picked = new Set([...body.querySelectorAll("input[data-id]:checked")].map(i => +i.dataset.id));
    const chosen = courses.filter(c => picked.has(c.id));
    if (!chosen.length) { say("Nothing ticked."); foot.innerHTML = ""; return; }
    foot.innerHTML = '<div style="color:#555">Keep this tab open. You can close the panel to stop.</div>';

    const pickCaption = caps => {
      const en = (caps || []).filter(c => /^en/i.test(c.locale_id || ""));
      return en.find(c => c.source !== "auto") || en[0] || (caps || [])[0];
    };
    const save = (list, n) => {
      const blob = new Blob([JSON.stringify({ format: "udemy-export-v1", exported_at: new Date().toISOString(), courses: list })], { type: "application/json" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob); a.download = "udemy-export-" + n + ".json";
      document.body.appendChild(a); a.click(); setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
    };

    let batch = [], fileNo = 0, noText = 0;
    for (const [ci, c] of chosen.entries()) {
      if (stop) return;
      say("Course " + (ci + 1) + " of " + chosen.length + ": " + c.title + "\nReading outline…");
      const items = [];
      let q = "courses/" + c.id + "/subscriber-curriculum-items/?page_size=200&curriculum_types=chapter,lecture&fields[chapter]=title,object_index&fields[lecture]=title,object_index,asset&fields[asset]=asset_type,captions,body";
      while (q) { const d = await api(q); items.push(...d.results); q = nextPath(d.next); await sleep(PAUSE_MS); }

      const lectures = [];
      let chapter = "", position = 0;
      for (const it of items) {
        if (stop) return;
        if (it._class === "chapter") { chapter = it.title; continue; }
        if (it._class !== "lecture" || !it.asset) continue;
        position += 1;
        const lec = { id: it.id, chapter, title: it.title, position, kind: "video" };
        let asset = it.asset;
        say("Course " + (ci + 1) + " of " + chosen.length + ": " + c.title + "\nLecture " + position + ": " + it.title);
        if (asset.asset_type === "Article") {
          if (asset.body === undefined) {
            asset = (await api("users/me/subscribed-courses/" + c.id + "/lectures/" + it.id + "/?fields[lecture]=asset&fields[asset]=asset_type,body")).asset || {};
            await sleep(PAUSE_MS);
          }
          if (asset.body) { lec.kind = "article"; lec.text = asset.body; }
        } else if (asset.asset_type === "Video") {
          if (asset.captions === undefined) {
            asset = (await api("users/me/subscribed-courses/" + c.id + "/lectures/" + it.id + "/?fields[lecture]=asset&fields[asset]=captions")).asset || {};
            await sleep(PAUSE_MS);
          }
          const cap = pickCaption(asset.captions);
          if (cap && cap.url) {
            const r = await fetch(cap.url, { credentials: "omit" });
            if (r.ok) lec.vtt = await r.text();
            await sleep(PAUSE_MS);
          }
        }
        if (lec.vtt || lec.text) lectures.push(lec); else noText += 1;
      }
      batch.push({ id: c.id, title: c.title, url: c.url, image: c.image_240x135, lectures });
      if (batch.length === PER_FILE) { save(batch, ++fileNo); batch = []; }
    }
    if (batch.length) save(batch, ++fileNo);
    say("Done. Saved " + fileNo + " file(s) to your Downloads folder.\n\nNow open the Courses app → Settings → Import, and upload them." +
      (noText ? "\n\n(" + noText + " lecture(s) had no transcript or text and were skipped.)" : ""));
  } catch (e) {
    say("Stopped: " + e.message);
  }
})();
