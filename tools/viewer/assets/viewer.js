/* Read-only viewer. Renders pages on the left, extracted structure on the right.
   No network access, no build step: everything comes from the inline #data block. */
(function () {
  "use strict";

  var data = JSON.parse(document.getElementById("data").textContent);
  var pagesEl = document.getElementById("pages");
  var groupsEl = document.getElementById("groups");
  var chipsEl = document.getElementById("chips");

  var ORDER = ["write", "route", "note", "unseen", "installation", "fact", "material", "apparatus"];
  var LABEL = {};
  var COLOR = {};
  Object.keys(data.kinds).forEach(function (k) {
    LABEL[k] = data.kinds[k].label;
    COLOR[k] = data.kinds[k].color;
  });

  var refItems = new Map();   // "p8:native_text:8" -> [itemId]
  var itemById = new Map();
  var boxesByRef = new Map();
  var refMeta = new Map();    // ref -> { page, method } from the page payload
  var current = [];           // boxes currently flashed
  var zoom = 1;

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null && text !== "") node.textContent = String(text);
    return node;
  }

  /* ------------------------------------------------------------- pages */

  function renderPages() {
    data.pages.forEach(function (page) {
      ((page.boxes || []).concat(page.blocks || [])).forEach(function (block) {
        if (!refMeta.has(block.ref)) {
          refMeta.set(block.ref, { page: page.page, method: block.method });
        }
      });

      var section = el("section", "page");
      section.id = "p" + page.page;

      var head = el("div", "phead");
      head.appendChild(el("span", "t", "стр. " + page.page));
      head.appendChild(el("span", "t", page.px[0] + " × " + page.px[1] + " px · " +
        page.size_pt[0] + " × " + page.size_pt[1] + " pt"));
      section.appendChild(head);

      var sheet = el("div", "sheet");
      var img = el("img");
      img.loading = "lazy";
      img.decoding = "async";
      img.src = page.img;
      img.alt = "страница " + page.page;
      sheet.appendChild(img);

      var overlay = el("div", "ov");
      page.boxes.forEach(function (box) {
        var node = el("span", "box k-" + box.kind + (box.method === "ocr" ? " ocr" : ""));
        node.style.left = box.x + "%";
        node.style.top = box.y + "%";
        node.style.width = box.w + "%";
        node.style.height = box.h + "%";
        node.style.borderColor = COLOR[box.kind] || "#888";
        node.style.background = (COLOR[box.kind] || "#888") + "22";
        node.title = box.ref;
        node.dataset.ref = box.ref;
        node.addEventListener("click", function () { jumpToItem(box.ref); });
        overlay.appendChild(node);
        if (!boxesByRef.has(box.ref)) boxesByRef.set(box.ref, []);
        boxesByRef.get(box.ref).push(node);
      });
      sheet.appendChild(overlay);

      if (page.blocks && page.blocks.length) {
        var plain = el("div", "ov");
        page.blocks.forEach(function (block) {
          var node = el("span", "box block" + (block.method === "ocr" ? " ocr" : ""));
          node.style.left = block.x + "%";
          node.style.top = block.y + "%";
          node.style.width = block.w + "%";
          node.style.height = block.h + "%";
          node.title = block.ref;
          plain.appendChild(node);
        });
        sheet.appendChild(plain);
      }

      section.appendChild(sheet);
      pagesEl.appendChild(section);
    });
  }

  /* ------------------------------------------------------------- panel */

  function renderPanel() {
    if (data.workbook && data.workbook.writes) {
      var banner = el("div", "book-banner");
      banner.appendChild(el("b", null, "В Excel: "));
      banner.appendChild(document.createTextNode(data.workbook.writes + " записей"));
      if (data.workbook.sheets && data.workbook.sheets.length) {
        banner.appendChild(document.createTextNode(" · " + data.workbook.sheets.join(", ")));
      }
      if (data.workbook.extraSheets && data.workbook.extraSheets.length) {
        banner.appendChild(document.createTextNode(
          " · +" + data.workbook.extraSheets.length + " листов аудита"));
      }
      chipsEl.parentNode.insertBefore(banner, chipsEl);
    }

    var present = ORDER.filter(function (k) { return data.counts[k]; });

    present.forEach(function (kind) {
      var chip = el("button", "chip");
      chip.dataset.kind = kind;
      var dot = el("span", "dot");
      dot.style.background = COLOR[kind];
      chip.appendChild(dot);
      chip.appendChild(el("span", null, LABEL[kind]));
      chip.appendChild(el("span", "n", data.counts[kind]));
      chip.addEventListener("click", function () { toggleKind(kind, chip); });
      chipsEl.appendChild(chip);
    });

    var preset = el("button", "chip", "только шаг 5");
    preset.style.fontStyle = "italic";
    preset.addEventListener("click", function () {
      var only = { route: 1, note: 1, installation: 1, unseen: 1 };
      Array.prototype.forEach.call(chipsEl.querySelectorAll(".chip[data-kind]"), function (chip) {
        setKind(chip.dataset.kind, chip, !only[chip.dataset.kind]);
      });
      preset.classList.toggle("off");
    });
    chipsEl.appendChild(preset);

    present.forEach(function (kind) {
      var items = data.items.filter(function (i) { return i.kind === kind; });
      var group = el("details", "group");
      group.id = "group-" + kind;
      group.open = kind === "route" || kind === "unseen";
      var summary = el("summary");
      var dot = el("span", "dot");
      dot.style.background = COLOR[kind];
      summary.appendChild(dot);
      summary.appendChild(el("span", null, LABEL[kind]));
      summary.appendChild(el("span", "n", items.length));
      group.appendChild(summary);
      if (data.kinds[kind].desc) group.appendChild(el("p", "group-desc", data.kinds[kind].desc));

      items.forEach(function (entry) { group.appendChild(renderItem(entry)); });
      groupsEl.appendChild(group);
    });
  }

  function renderItem(entry) {
    itemById.set(entry.id, entry);
    entry.refs.forEach(function (ref) {
      if (!refItems.has(ref)) refItems.set(ref, []);
      refItems.get(ref).push(entry.id);
    });

    var card = el("details", "item k-" + entry.kind);
    card.id = "item-" + entry.id;

    var summary = el("summary");
    var dot = el("span", "dot");
    dot.style.background = COLOR[entry.kind];
    summary.appendChild(dot);
    summary.appendChild(el("span", "t", entry.title));

    if (entry.status === "held") summary.appendChild(el("span", "badge held", "удержано"));
    if (entry.status === "unseen") summary.appendChild(el("span", "badge unseen", "не разобрано"));

    var go = el("button", "go", "в PDF");
    var target = entry.refs.find(function (r) { return boxesByRef.has(r); });
    if (target) {
      go.title = "показать источник: " + target;
      go.addEventListener("click", function (event) {
        event.preventDefault();
        event.stopPropagation();
        locate(entry, target, true);
      });
    } else {
      go.disabled = true;
      go.title = "у этого элемента нет рамки на странице";
    }
    summary.appendChild(go);
    card.appendChild(summary);

    var body = el("div", "body");
    if (entry.sub) body.appendChild(el("p", "sub", entry.sub));
    if (entry.why) {
      var why = el("p", "why");
      why.appendChild(el("b", null, "почему здесь: "));
      why.appendChild(document.createTextNode(entry.why));
      body.appendChild(why);
    }

    if (entry.refs.length) {
      var sources = el("div", "refs");
      sources.appendChild(el("span", "refs-label", "источники"));
      entry.refs.forEach(function (ref) {
        var meta = refMeta.get(ref) || {};
        var label = meta.page ? "стр. " + meta.page : ref;
        var button = el("button", "ref", label + (meta.method === "ocr" ? " · OCR" : ""));
        button.title = ref;
        if (boxesByRef.has(ref)) {
          button.addEventListener("click", function () { locate(entry, ref, true); });
        } else {
          button.classList.add("plain");
          button.title = ref + " (блок без рамки на странице)";
        }
        sources.appendChild(button);
      });
      body.appendChild(sources);
    }

    if (entry.fields && entry.fields.length) {
      var dl = el("dl");
      entry.fields.forEach(function (pair) {
        if (pair[1] === "" || pair[1] === "—") return;
        dl.appendChild(el("dt", null, pair[0]));
        dl.appendChild(el("dd", null, pair[1]));
      });
      if (dl.children.length) body.appendChild(dl);
    }
    if (entry.text && entry.text.trim()) body.appendChild(el("pre", null, entry.text.trim()));
    card.appendChild(body);
    return card;
  }

  /* ---------------------------------------------------------- behaviour */

  function toggleKind(kind, chip) {
    setKind(kind, chip, !chip.classList.contains("off"));
  }

  function setKind(kind, chip, off) {
    chip.classList.toggle("off", off);
    var group = document.getElementById("group-" + kind);
    if (group) group.classList.toggle("hidden", off);
    Array.prototype.forEach.call(pagesEl.querySelectorAll(".k-" + kind), function (node) {
      node.classList.toggle("hidden", off);
    });
  }

  function clearFocus() {
    current.forEach(function (node) { node.classList.remove("on"); });
    current = [];
    pagesEl.classList.remove("focusing");
  }

  function locate(entry, ref, fromPanel) {
    clearFocus();
    var page = null;
    (boxesByRef.get(ref) || []).forEach(function (node) {
      node.classList.add("on");
      current.push(node);
      if (!page) page = node.closest(".page");
    });
    pagesEl.classList.add("focusing");
    if (page) {
      page.scrollIntoView({ behavior: "smooth", block: "start" });
      page.classList.remove("flash");
      void page.offsetWidth;
      page.classList.add("flash");
    }
    var card = document.getElementById("item-" + entry.id);
    if (card) {
      card.open = true;
      var group = card.closest("details.group");
      if (group) group.open = true;
      if (!fromPanel) card.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
    window.setTimeout(clearFocus, 3200);
  }

  function jumpToItem(ref) {
    var ids = refItems.get(ref) || [];
    if (!ids.length) return;
    var entry = itemById.get(ids[0]);
    if (!entry) return;
    var card = document.getElementById("item-" + entry.id);
    if (!card) return;
    card.open = true;
    var group = card.closest("details.group");
    if (group) group.open = true;
    card.scrollIntoView({ behavior: "smooth", block: "center" });
    clearFocus();
    (boxesByRef.get(ref) || []).forEach(function (node) {
      node.classList.add("on");
      current.push(node);
    });
    pagesEl.classList.add("focusing");
    window.setTimeout(clearFocus, 2600);
  }

  /* --------------------------------------------------------------- zoom */

  function applyZoom() {
    var base = pagesEl.clientWidth || 800;
    var width = Math.round(base * zoom);
    Array.prototype.forEach.call(pagesEl.querySelectorAll(".page"), function (page) {
      page.style.width = width + "px";
    });
  }

  document.getElementById("zoom-in").addEventListener("click", function () {
    zoom = Math.min(1.8, Math.round((zoom + 0.15) * 100) / 100);
    applyZoom();
  });
  document.getElementById("zoom-out").addEventListener("click", function () {
    zoom = Math.max(0.5, Math.round((zoom - 0.15) * 100) / 100);
    applyZoom();
  });

  var blocksBtn = document.getElementById("toggle-blocks");
  blocksBtn.addEventListener("click", function () {
    var on = pagesEl.classList.toggle("show-blocks");
    blocksBtn.classList.toggle("on", on);
    blocksBtn.textContent = on ? "скрыть блоки" : "все блоки";
  });

  var bookLink = document.getElementById("workbook");
  if (bookLink && data.workbook && data.workbook.file) {
    bookLink.hidden = false;
    bookLink.href = data.workbook.file;
    bookLink.title = "скачать книгу только с листами шаблона";
  }

  var fullLink = document.getElementById("workbook-full");
  if (fullLink && data.workbook && data.workbook.full) {
    fullLink.hidden = false;
    fullLink.href = data.workbook.full;
    fullLink.title = "скачать книгу с листами аудита";
  }

  var previewLink = document.getElementById("workbook-preview");
  if (previewLink && data.workbook && data.workbook.preview) {
    previewLink.hidden = false;
    previewLink.href = data.workbook.preview;
    previewLink.title = "прямое чтение workbook.xlsx без Excel";
  }
  window.addEventListener("resize", applyZoom);

  /* --------------------------------------------------------------- boot */

  renderPages();
  renderPanel();
  applyZoom();
})();
