/* Read-only viewer. Renders pages on the left, extracted structure on the right.
   No network access, no build step: everything comes from the inline #data block. */
(function () {
  "use strict";

  var data = JSON.parse(document.getElementById("data").textContent);
  var pagesEl = document.getElementById("pages");
  var groupsEl = document.getElementById("groups");
  var chipsEl = document.getElementById("chips");
  var pop = document.getElementById("block-pop");
  var popNum = document.getElementById("pop-num");
  var popMeta = document.getElementById("pop-meta");
  var popText = document.getElementById("pop-text");
  var popCard = document.getElementById("pop-card");
  var popClose = document.getElementById("pop-close");
  var searchWrap = document.getElementById("search-wrap");
  var searchEl = document.getElementById("search");
  var searchResults = document.getElementById("search-results");
  var coverageEl = document.getElementById("coverage");
  var coverageText = document.getElementById("coverage-text");
  var pageJump = document.getElementById("page-jump");
  var zoomFit = document.getElementById("zoom-fit");
  var confidenceToggle = document.getElementById("opt-confidence");
  var lensLegend = document.getElementById("lens-legend");
  var paneBar = document.getElementById("panebar");
  var paneThumb = document.getElementById("panethumb");

  var ORDER = ["table", "tableframe", "route", "installation", "fact", "material",
               "apparatus", "note", "packet", "unseen", "write"];

  /* Chips read as one legend: what was found, what was refused, what was
     written. The same grouping answers "why are there eight kinds?" without a
     glossary. */
  var CHIP_SECTIONS = [
    { title: "Найдено", kinds: ["route", "installation", "fact", "material", "apparatus"] },
    { title: "Разметка", kinds: ["table", "tableframe"] },
    { title: "Отклонено", kinds: ["note", "unseen"] },
    { title: "На проверку", kinds: ["packet"] },
    { title: "Записано", kinds: ["write"] },
  ];
  var TRIGGER = /строительств|монтаж|установк/i;
  var LABEL = {};
  var COLOR = {};
  Object.keys(data.kinds).forEach(function (k) {
    LABEL[k] = data.kinds[k].label;
    COLOR[k] = data.kinds[k].color;
  });

  var refItems = new Map();   // "p8:native_text:8" -> [itemId]
  var itemById = new Map();
  var boxesByRef = new Map();
  var nodeByRef = new Map();  // ref -> rendered box nodes, claimed or not
  var cellsByItem = new Map(); // fact card id -> rendered cell-proof nodes
  var blockData = new Map();  // ref -> box/block payload, including raw text
  var allBlocks = [];         // flat index for the block lists and search
  var refMeta = new Map();    // ref -> { page, method } from the page payload
  var current = [];           // boxes currently flashed
  var unseenItems = [];
  var unseenCursor = -1;
  var soloKind = null;        // active chip filter; null shows every group
  var zoom = 1;

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null && text !== "") node.textContent = String(text);
    return node;
  }

  function plural(n, one, few, many) {
    if (n % 10 === 1 && n % 100 !== 11) return one;
    if (n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 12 || n % 100 > 14)) return few;
    return many;
  }

  function refIndex(ref) {
    var match = /:(\d+)$/.exec(ref || "");
    return match ? parseInt(match[1], 10) : null;
  }

  function pageOf(ref) {
    var match = /^p(\d+):/.exec(ref || "");
    return match ? parseInt(match[1], 10) : null;
  }

  function oneLine(text, limit) {
    var value = String(text || "").replace(/\s+/g, " ").trim();
    limit = limit || 240;
    return value.length <= limit ? value : value.slice(0, limit - 1) + "…";
  }

  function indexBlock(page, block, claimed) {
    blockData.set(block.ref, block);
    if (!refMeta.has(block.ref)) {
      refMeta.set(block.ref, { page: page.page, method: block.method });
    }
    allBlocks.push({
      ref: block.ref,
      page: page.page,
      method: block.method,
      text: block.text || "",
      score: block.score,
      kind: block.kind || "",
      claimed: claimed,
      index: refIndex(block.ref)
    });
  }

  /* ------------------------------------------------------------- pages */

  /* The extractor stores blocks in a fixed order: OCR is sorted by (y, x) of
     the top-left corner, native text keeps PDF content-stream order. The number
     is that stored index + 1, so it matches the ref `p3:ocr:12` exactly. */
  function renderOrder(page, order) {
    var layer = el("div", "ov order-layer");
    var W = page.px[0];
    var H = page.px[1];
    var NS = "http://www.w3.org/2000/svg";
    var svg = document.createElementNS(NS, "svg");
    svg.setAttribute("class", "order-arrows");
    svg.setAttribute("viewBox", "0 0 " + W + " " + H);
    svg.setAttribute("preserveAspectRatio", "none");

    var markerId = "arrow-p" + page.page;
    var defs = document.createElementNS(NS, "defs");
    var marker = document.createElementNS(NS, "marker");
    marker.setAttribute("id", markerId);
    marker.setAttribute("markerWidth", "5");
    marker.setAttribute("markerHeight", "5");
    marker.setAttribute("refX", "4");
    marker.setAttribute("refY", "2.5");
    marker.setAttribute("orient", "auto");
    marker.setAttribute("markerUnits", "strokeWidth");
    var tip = document.createElementNS(NS, "path");
    tip.setAttribute("d", "M0,0 L5,2.5 L0,5 z");
    marker.appendChild(tip);
    defs.appendChild(marker);
    svg.appendChild(defs);

    function cx(box) { return (box.x + box.w / 2) * W / 100; }
    function cy(box) { return (box.y + box.h / 2) * H / 100; }
    var stroke = Math.max(1, W / 900);

    function line(prev, next) {
      var x1 = cx(prev), y1 = cy(prev), x2 = cx(next), y2 = cy(next);
      if (Math.abs(x2 - x1) + Math.abs(y2 - y1) < 2) return;
      var seg = document.createElementNS(NS, "line");
      seg.setAttribute("x1", x1); seg.setAttribute("y1", y1);
      seg.setAttribute("x2", x2); seg.setAttribute("y2", y2);
      seg.setAttribute("stroke", "#c92a4a");
      seg.setAttribute("stroke-width", stroke);
      seg.setAttribute("stroke-opacity", ".34");
      seg.setAttribute("stroke-linecap", "round");
      seg.setAttribute("marker-end", "url(#" + markerId + ")");
      svg.appendChild(seg);
    }

    order.forEach(function (entry, i) {
      if (i) line(order[i - 1].box, entry.box);
    });
    layer.appendChild(svg);

    order.forEach(function (entry) {
      var box = entry.box;
      var num = el("span", "order-num" + (box.method === "ocr" ? " ocr" : ""),
        entry.index + 1);
      num.style.left = box.x + "%";
      num.style.top = box.y + "%";
      num.title = (box.ref || "") + (box.method === "ocr" ? " · OCR" : " · native") +
        " · order " + (entry.index + 1);
      num.dataset.ref = box.ref || "";
      layer.appendChild(num);
    });
    return layer;
  }

  function setBlockFilter(details, value) {
    details.dataset.filter = value;
    Array.prototype.forEach.call(details.querySelectorAll(".bl-filter"), function (button) {
      button.classList.toggle("on", button.dataset.filter === value);
    });
  }

  /* A page-local list of every block: number, text, channel, confidence and
     whether any artifact claimed it. The number overlay is for the eye; this
     is for reading and searching on dense drawing pages. */
  function renderBlockList(page, order) {
    var details = el("details", "block-list");
    details.id = "blocks-" + page.page;
    details.dataset.filter = "all";

    var used = order.filter(function (entry) {
      return entry.box.kind && entry.box.kind !== "unseen";
    }).length;
    var audit = order.filter(function (entry) { return entry.box.kind === "unseen"; }).length;
    var summary = el("summary");
    summary.appendChild(el("span", "t", "блоки: " + order.length));
    summary.appendChild(el("span", "muted",
      "использовано " + used + " · не учтено " + audit +
      " · без ключевого слова " + (order.length - used - audit)));
    summary.title = "«не учтено» — в блоке есть ключевое слово, но ни одна карточка " +
      "на него не ссылается. «без ключевого слова» — разбор такой блок не искал.";
    details.appendChild(summary);
    details.appendChild(el("p", "bl-legend",
      "«не учтено» — есть слово «строительств/монтаж/установк», но карточки на блок " +
      "не ссылаются. «без ключевого слова» — таких слов в блоке нет."));

    var filters = el("div", "bl-filters");
    [["all", "all"], ["used", "used"], ["free", "unused"]]
      .forEach(function (def) {
        var button = el("button", "bl-filter" + (def[0] === "all" ? " on" : ""), def[1]);
        button.type = "button";
        button.dataset.filter = def[0];
        button.addEventListener("click", function () { setBlockFilter(details, def[0]); });
        filters.appendChild(button);
      });
    details.appendChild(filters);

    var rows = el("div", "bl-rows");
    order.forEach(function (entry) {
      var box = entry.box;
      var audit = box.kind === "unseen";
      var claimed = !!box.kind && !audit;
      var row = el("button", "bl-row");
      row.type = "button";
      row.dataset.ref = box.ref;
      row.dataset.used = claimed ? "1" : "0";
      row.title = box.ref;
      row.appendChild(el("span", "bl-num" + (box.method === "ocr" ? " ocr" : ""),
        entry.index + 1));

      var body = el("span", "bl-body");
      body.appendChild(el("span", "bl-text", oneLine(box.text, 240) || "(без текста)"));
      var meta = box.method === "ocr" ? "OCR" : "native";
      if (box.method === "ocr" && box.score !== null && box.score !== undefined) {
        meta += " " + Math.round(Number(box.score) * 100) + "%";
      }
      meta += claimed ? " · " + (LABEL[box.kind] || box.kind)
        : (audit ? " · не учтено" : " · без ключевого слова");
      body.appendChild(el("span", "bl-meta", meta));
      row.appendChild(body);
      row.addEventListener("click", function () {
        focusBlock(box.ref, true);
        openCardFor(box.ref, true);
      });
      rows.appendChild(row);
    });
    details.appendChild(rows);
    return details;
  }

  function focusBlock(ref, reveal) {
    var nodes = nodeByRef.get(ref) || [];
    if (!nodes.length) return;
    if (reveal) {
      var details = document.getElementById("blocks-" + pageOf(ref));
      if (details) {
        details.open = true;
        setBlockFilter(details, "all");
      }
    }
    clearFocus();
    var page = null;
    nodes.forEach(function (node) {
      node.classList.remove("hidden");
      node.classList.add("on");
      current.push(node);
      if (!page) page = node.closest(".page");
    });
    pagesEl.classList.add("focusing");
    nodes[0].scrollIntoView({ behavior: "smooth", block: "center" });
    if (page) {
      page.classList.remove("flash");
      void page.offsetWidth;
      page.classList.add("flash");
    }
    window.setTimeout(clearFocus, 3200);
  }

  /* Raw text of one stored block, anchored to the number that was pressed. */
  function showBlock(ref, anchor) {
    var box = blockData.get(ref);
    if (!box) return;
    var match = /:(\d+)$/.exec(ref);
    var index = match ? parseInt(match[1], 10) : null;
    popNum.textContent = index === null ? "?" : index + 1;

    var bits = [ref, box.method === "ocr" ? "OCR" : "native"];
    if (box.score !== null && box.score !== undefined) {
      bits.push("conf " + Math.round(Number(box.score) * 100) + "%");
    }
    if (box.kind && LABEL[box.kind]) bits.push(LABEL[box.kind]);
    popMeta.textContent = bits.join(" · ");

    var text = (box.text || "").trim();
    popText.textContent = text || "(блок без текста)";

    if (refItems.has(ref)) {
      popCard.hidden = false;
      popCard.dataset.ref = ref;
    } else {
      popCard.hidden = true;
      delete popCard.dataset.ref;
    }

    pop.hidden = false;
    pop.style.left = "8px";
    pop.style.top = "8px";
    var rect = anchor.getBoundingClientRect();
    var width = pop.offsetWidth;
    var height = pop.offsetHeight;
    var left = Math.min(Math.max(8, rect.left), window.innerWidth - width - 8);
    var top = rect.bottom + 8;
    if (top + height > window.innerHeight - 8) top = Math.max(8, rect.top - height - 8);
    pop.style.left = Math.round(left) + "px";
    pop.style.top = Math.round(top) + "px";
  }

  /* OCR confidence comes from the extractor, not from this viewer. Two tiers
     are enough to separate "check this" from "probably fine". */
  var CONF_LOW = 0.3;
  var CONF_MID = 0.6;

  function confClass(block) {
    if (block.method !== "ocr" || block.score == null) return "";
    if (block.score < CONF_LOW) return " conf-low";
    if (block.score < CONF_MID) return " conf-mid";
    return "";
  }

  function channelClass(block) {
    if (block.kind === "table" || block.kind === "tableframe") return "";
    return block.method === "ocr" ? " m-ocr" : " m-native";
  }

  function confLabel(score) {
    if (score == null) return "";
    var pct = score * 100;
    if (pct > 0 && pct < 1) return "<1%";
    return Math.round(pct) + "%";
  }

  function renderPages() {
    data.pages.forEach(function (page) {
      page.boxes.forEach(function (box) {
        indexBlock(page, box, box.kind !== "unseen");
      });
      var unclaimedBlocks = (page.blocks || []).filter(function (block) {
        return !block.claimed;
      });
      unclaimedBlocks.forEach(function (block) { indexBlock(page, block, false); });

      var total = page.boxes.length + unclaimedBlocks.length;
      var used = page.boxes.filter(function (box) { return box.kind !== "unseen"; }).length;
      var audit = page.boxes.filter(function (box) { return box.kind === "unseen"; }).length +
        unclaimedBlocks.filter(function (block) {
          return TRIGGER.test(block.text || "");
        }).length;

      var section = el("section", "page");
      section.id = "p" + page.page;

      var head = el("div", "phead");
      head.appendChild(el("span", "t", "стр. " + page.page + " · " + total + " блоков"));
      var stats = el("span", "t");
      stats.appendChild(document.createTextNode(used + " использовано"));
      if (audit) stats.appendChild(el("b", "gap", " · " + audit + " не учтено"));
      stats.appendChild(document.createTextNode(" · " + page.px[0] + " × " + page.px[1] +
        " px · " + page.size_pt[0] + " × " + page.size_pt[1] + " pt"));
      head.appendChild(stats);
      section.appendChild(head);

      var sheet = el("div", "sheet");
      var img = el("img");
      img.loading = "lazy";
      img.decoding = "async";
      /* Reserve the page's aspect ratio before the lazy image loads, otherwise
         pages above the viewport change height mid-scroll and a zoom anchor
         cannot be computed reliably. */
      if (page.px && page.px.length === 2) {
        img.width = page.px[0];
        img.height = page.px[1];
      }
      img.src = page.img;
      img.alt = "страница " + page.page;
      sheet.appendChild(img);

      if (page.tableGrids && page.tableGrids.length) {
        var grids = el("div", "ov grid-layer");
        page.tableGrids.forEach(function (grid) {
          grid.cells.forEach(function (cell, index) {
            var node = el("span", "grid-cell" + (grid.sheet_frame ? " frame" : ""));
            node.style.left = cell.x + "%";
            node.style.top = cell.y + "%";
            node.style.width = cell.w + "%";
            node.style.height = cell.h + "%";
            node.title = grid.table_id + " · cell " + (index + 1) +
              (grid.sheet_frame ? " · sheet frame" : "");
            grids.appendChild(node);
          });
        });
        sheet.appendChild(grids);
      }

      /* Text blocks are the base layer: every extracted block is drawn here,
         used or not. Evidence boxes are an overlay above it. */
      if (page.blocks && page.blocks.length) {
        var plain = el("div", "ov");
        page.blocks.forEach(function (block) {
          var node = el("span", "box block" +
            (block.claimed ? " claimed" : "") +
            (block.method === "ocr" ? " ocr" : "") + channelClass(block) + confClass(block));
          node.style.left = block.x + "%";
          node.style.top = block.y + "%";
          node.style.width = block.w + "%";
          node.style.height = block.h + "%";
          node.title = block.ref;
          plain.appendChild(node);
          if (!nodeByRef.has(block.ref)) nodeByRef.set(block.ref, []);
          nodeByRef.get(block.ref).push(node);
        });
        sheet.appendChild(plain);
      }

      var overlay = el("div", "ov");
      /* Table outlines span the whole grid. Draw them first so ordinary
         evidence boxes inside the grid stay on top and remain clickable. */
      var pageBoxes = page.boxes.slice().sort(function (a, b) {
        function layer(box) {
          return box.kind === "table" || box.kind === "tableframe" ? 0 : 1;
        }
        return layer(a) - layer(b);
      });
      pageBoxes.forEach(function (box) {
        var node = el("span", "box k-" + box.kind +
          (box.method === "ocr" ? " ocr" : "") + channelClass(box) + confClass(box));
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
        if (!nodeByRef.has(box.ref)) nodeByRef.set(box.ref, []);
        nodeByRef.get(box.ref).push(node);
      });
      sheet.appendChild(overlay);

      /* Fact cells: the exact grid cells that produced a value. A separate
         layer from block evidence, so a low-confidence cell stays visible as
         review and never looks like a confirmed reading. */
      if (page.cells && page.cells.length) {
        var proof = el("div", "ov cell-layer");
        page.cells.forEach(function (cell) {
          var node = el("span", "cell-proof" + (cell.review ? " review" : ""));
          node.style.left = cell.x + "%";
          node.style.top = cell.y + "%";
          node.style.width = cell.w + "%";
          node.style.height = cell.h + "%";
          var parts = cell.labels.slice(0, 3).join("; ");
          if (cell.labels.length > 3) parts += "; …";
          node.title = "ячейка: " + cell.text +
            (cell.conf == null ? " · точное чтение" : " · уверенность " + cell.conf) +
            (cell.review ? " · НЕ ПОДТВЕРЖДЕНО, только проверка" : "") +
            " · " + parts + " · " + cell.ref;
          if (cell.card) {
            node.addEventListener("click", function (event) {
              event.stopPropagation();
              showCellFact(cell);
            });
            if (!cellsByItem.has(cell.card)) cellsByItem.set(cell.card, []);
            cellsByItem.get(cell.card).push(node);
          }
          proof.appendChild(node);
        });
        sheet.appendChild(proof);
      }

      var order = [];
      var seen = {};
      (page.boxes || []).concat(page.blocks || []).forEach(function (box) {
        var match = /:(\d+)$/.exec(box.ref || "");
        if (!match || seen[box.ref]) return;
        seen[box.ref] = true;
        order.push({ box: box, index: parseInt(match[1], 10) });
      });
      order.sort(function (a, b) { return a.index - b.index; });
      if (order.length) sheet.appendChild(renderOrder(page, order));

      section.appendChild(sheet);
      if (order.length) section.appendChild(renderBlockList(page, order));
      pagesEl.appendChild(section);
    });
  }

  /* ------------------------------------------------------------- panel */

  function renderPanel() {
    if (data.workbook && data.workbook.writes) {
      var banner = el("div", "book-banner");
      banner.appendChild(el("b", null, "В Excel: "));
      banner.appendChild(document.createTextNode(data.workbook.writes + " " +
        plural(data.workbook.writes, "запись", "записи", "записей")));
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

    var reset = el("button", "chip-reset", "reset");
    reset.type = "button";
    reset.title = "show every group again";
    reset.hidden = true;
    reset.addEventListener("click", function () {
      setSolo(null);
    });

    CHIP_SECTIONS.forEach(function (section) {
      var kinds = section.kinds.filter(function (k) { return data.counts[k]; });
      if (!kinds.length) return;
      var box = el("div", "chip-section");
      var head = el("div", "chip-head");
      head.appendChild(el("span", "chip-title", section.title));
      if (!chipsEl.querySelector(".chip-head .chip-reset")) head.appendChild(reset);
      box.appendChild(head);

      var grid = el("div", "chip-grid");
      kinds.forEach(function (kind) {
        var chip = el("button", "chip");
        chip.type = "button";
        chip.dataset.kind = kind;
        chip.title = "show only " + LABEL[kind];
        var dot = el("span", "dot");
        dot.style.background = COLOR[kind];
        chip.appendChild(dot);
        chip.appendChild(el("span", "label", LABEL[kind]));
        chip.appendChild(el("span", "n", data.counts[kind]));
        chip.addEventListener("click", function () { toggleKind(kind); });
        grid.appendChild(chip);
      });
      box.appendChild(grid);
      chipsEl.appendChild(box);
    });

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

  /* Four compact steps inside a card: where the block is, what it became, how
     it was decided, and whether it reached the workbook. */
  function renderTrace(entry) {
    var wrap = el("div", "trace");
    entry.trace.forEach(function (step, i) {
      if (i) wrap.appendChild(el("span", "trace-arrow", "↓"));
      var row = el("div", "trace-row t-" + (step.state || "ok"));
      row.appendChild(el("span", "trace-label", step.label));
      var value = el("span", "trace-value", step.value || "—");
      row.appendChild(value);
      if (step.state === "source") {
        var shaky = null;
        (entry.refs || []).forEach(function (ref) {
          var block = blockData.get(ref);
          if (!block || block.method !== "ocr" || block.score == null) return;
          if (block.score >= CONF_MID) return;
          if (!shaky || block.score < shaky.score) shaky = block;
        });
        if (shaky) {
          var pct = confLabel(shaky.score);
          var badge = el("span", "conf-badge" + (shaky.score < CONF_LOW ? "" : " mid"),
            "OCR " + pct);
          badge.title = "самый слабый источник распознан с уверенностью " + pct;
          value.appendChild(badge);
        }
        var target = (entry.refs || []).find(function (ref) { return boxesByRef.has(ref); });
        if (target) {
          row.classList.add("clickable");
          row.title = "show source: " + target;
          row.addEventListener("click", function () { locate(entry, target, true); });
        }
      }
      wrap.appendChild(row);
    });
    return wrap;
  }

  function renderItem(entry) {
    itemById.set(entry.id, entry);
    entry.refs.forEach(function (ref) {
      if (!refItems.has(ref)) refItems.set(ref, []);
      refItems.get(ref).push(entry.id);
    });

    var card = el("details", "item k-" + entry.kind);
    card.id = "item-" + entry.id;
    card.addEventListener("toggle", function () {
      if (!card.open) return;
      var group = card.closest("details.group");
      if (group) group.open = true;
      setHash("#item-" + entry.id);
    });

    var summary = el("summary");
    var dot = el("span", "dot");
    dot.style.background = COLOR[entry.kind];
    summary.appendChild(dot);
    summary.appendChild(el("span", "t", entry.title));

    if (entry.status === "held") {
      var held = entry.kind === "route" ? "частично" : "не записано";
      summary.appendChild(el("span", "badge held", held));
    }
    if (entry.status === "unseen") summary.appendChild(el("span", "badge unseen", "не учтено"));

    var go = el("button", "go", "open PDF");
    var target = entry.refs.find(function (r) { return boxesByRef.has(r); });
    if (target) {
      go.title = "show source: " + target;
      go.addEventListener("click", function (event) {
        event.preventDefault();
        event.stopPropagation();
        locate(entry, target, true);
      });
    } else {
      go.disabled = true;
      go.title = "this item has no box on the page";
    }
    summary.appendChild(go);

    if (entry.kind === "write") {
      var key = (entry.title || "").split(" = ")[0].trim();
      if (key) {
        var cellLink = el("a", "go", "open cell");
        var preview = (data.workbook && data.workbook.preview) || "workbook-preview.html";
        cellLink.href = preview + "#cell=" + encodeURIComponent(key);
        cellLink.target = "_blank";
        cellLink.rel = "noopener";
        cellLink.title = "open " + key + " in the table";
        cellLink.addEventListener("click", function (event) { event.stopPropagation(); });
        summary.appendChild(cellLink);
      }
    }

    card.appendChild(summary);

    var body = el("div", "body");
    if (entry.sub) body.appendChild(el("p", "sub", entry.sub));
    if (entry.trace && entry.trace.length) body.appendChild(renderTrace(entry));
    if (entry.why) {
      var why = el("p", "why");
      why.appendChild(el("b", null, "Почему здесь: "));
      why.appendChild(document.createTextNode(entry.why));
      body.appendChild(why);
    }

    if (entry.refs.length) {
      var sources = el("div", "refs");
      sources.appendChild(el("span", "refs-label", "источники"));
      entry.refs.forEach(function (ref) {
        var meta = refMeta.get(ref) || {};
        var label = meta.page ? "стр. " + meta.page : ref;
        var block = blockData.get(ref);
        var conf = block && block.method === "ocr" && block.score != null &&
          block.score < CONF_MID ? " · " + confLabel(block.score) : "";
        var button = el("button", "ref",
          label + (meta.method === "ocr" ? " · OCR" : "") + conf);
        button.title = ref;
        if (boxesByRef.has(ref)) {
          button.addEventListener("click", function () { locate(entry, ref, true); });
        } else {
          button.classList.add("plain");
          button.title = ref + " (block without a box on the page)";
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

  /* --------------------------------------------------------------- search */

  function norm(value) { return String(value || "").toLowerCase(); }

  function itemHaystack(entry) {
    var parts = [entry.title, entry.sub, entry.text, entry.why];
    (entry.fields || []).forEach(function (pair) { parts.push(pair[0], pair[1]); });
    return norm(parts.join(" "));
  }

  function snippet(text, tokens) {
    var value = String(text || "").replace(/\s+/g, " ").trim();
    var lower = value.toLowerCase();
    var at = -1;
    tokens.some(function (token) {
      var found = lower.indexOf(token);
      if (found >= 0) { at = found; return true; }
      return false;
    });
    if (at < 0) return value.length <= 240 ? value : value.slice(0, 239) + "…";
    var start = Math.max(0, at - 60);
    var end = Math.min(value.length, start + 200);
    return (start ? "…" : "") + value.slice(start, end) + (end < value.length ? "…" : "");
  }

  function runSearch() {
    var tokens = norm(searchEl.value).split(/\s+/).filter(Boolean);
    searchResults.textContent = "";
    if (!tokens.length) {
      searchResults.hidden = true;
      return;
    }

    var blockHits = allBlocks.filter(function (block) {
      var text = norm(block.text);
      return tokens.every(function (token) { return text.indexOf(token) >= 0; });
    }).sort(function (a, b) {
      return a.page - b.page || a.index - b.index;
    });
    var itemHits = data.items.filter(function (entry) {
      var hay = itemHaystack(entry);
      return tokens.every(function (token) { return hay.indexOf(token) >= 0; });
    });
    var blocks = blockHits.slice(0, 50);
    var items = itemHits.slice(0, 15);

    if (!blockHits.length && !itemHits.length) {
      searchResults.appendChild(el("div", "sr-empty", "ничего не найдено"));
      searchResults.hidden = false;
      return;
    }

    if (blocks.length) {
      searchResults.appendChild(el("div", "sr-head", "блоки · " + blockHits.length +
        (blockHits.length > blocks.length ? " · первые " + blocks.length : "")));
      blocks.forEach(function (block) {
        var row = el("button", "sr");
        row.type = "button";
        var meta = "стр. " + block.page + " · №" + (block.index + 1) + " · " +
          (block.method === "ocr" ? "OCR" : "native");
        meta += block.kind === "unseen" ? " · не учтено"
          : (block.claimed ? " · " + (LABEL[block.kind] || block.kind) : " · без ключевого слова");
        row.appendChild(el("span", "sr-meta", meta));
        row.appendChild(el("span", "sr-text", snippet(block.text, tokens)));
        row.addEventListener("click", function () {
          searchResults.hidden = true;
          searchEl.blur();
          focusBlock(block.ref, true);
        });
        searchResults.appendChild(row);
      });
    }

    if (items.length) {
      searchResults.appendChild(el("div", "sr-head", "карточки · " + itemHits.length +
        (itemHits.length > items.length ? " · первые " + items.length : "")));
      items.forEach(function (entry) {
        var row = el("button", "sr");
        row.type = "button";
        var page = (entry.refs || []).map(pageOf).filter(function (value) { return value; })[0];
        row.appendChild(el("span", "sr-meta", "карточка · " + (LABEL[entry.kind] || entry.kind) +
          (page ? " · стр. " + page : "")));
        row.appendChild(el("span", "sr-text", oneLine(entry.title, 180)));
        row.addEventListener("click", function () {
          searchResults.hidden = true;
          searchEl.blur();
          var target = (entry.refs || []).find(function (ref) { return boxesByRef.has(ref); });
          locate(entry, target || (entry.refs || [])[0], true);
        });
        searchResults.appendChild(row);
      });
    }
    searchResults.hidden = false;
  }

  /* ------------------------------------------------------------- coverage */

  function anchorKey(entry) {
    var ref = (entry.refs || [])[0] || "";
    var index = refIndex(ref);
    return [(pageOf(ref) || 1e9), (index === null ? 1e9 : index)];
  }

  function updateCoverage() {
    coverageText.textContent = "не учтено: " + unseenItems.length + " " +
      plural(unseenItems.length, "блок", "блока", "блоков") + " без карточки" +
      (unseenCursor >= 0 ? " · " + (unseenCursor + 1) + " / " + unseenItems.length : "");
    coverageText.title = "Есть слово «строительств/монтаж/установк», но ни одна карточка " +
      "не ссылается на этот блок.";
  }

  function stepUnseen(delta) {
    if (!unseenItems.length) return;
    unseenCursor = unseenCursor < 0
      ? (delta > 0 ? 0 : unseenItems.length - 1)
      : (unseenCursor + delta + unseenItems.length) % unseenItems.length;
    var entry = unseenItems[unseenCursor];
    var target = (entry.refs || []).find(function (ref) { return boxesByRef.has(ref); });
    locate(entry, target || (entry.refs || [])[0], true);
    updateCoverage();
  }

  function initCoverage() {
    unseenItems = data.items.filter(function (entry) {
      return entry.kind === "unseen";
    }).sort(function (a, b) {
      var ka = anchorKey(a), kb = anchorKey(b);
      return ka[0] - kb[0] || ka[1] - kb[1];
    });
    if (!unseenItems.length) {
      coverageEl.hidden = true;
      return;
    }
    coverageEl.hidden = false;
    updateCoverage();
    document.getElementById("cov-prev").addEventListener("click", function () { stepUnseen(-1); });
    document.getElementById("cov-next").addEventListener("click", function () { stepUnseen(1); });
  }

  /* Every number opens the raw stored text, claimed or not. Claimed blocks get
     an extra button to the artifact card. */
  function wireOrderNumbers() {
    Array.prototype.forEach.call(document.querySelectorAll(".order-num"), function (num) {
      var ref = num.dataset.ref;
      if (!ref) return;
      num.classList.add("clickable");
      num.addEventListener("click", function (event) {
        event.stopPropagation();
        showBlock(ref, num);
      });
    });
  }

  /* ---------------------------------------------------------- behaviour */

  /* Clicking a tag shows only that group. Clicking it again, or the reset
     button, brings every group back. The active tag stays highlighted; the
     others are muted because their data is hidden. */
  function toggleKind(kind) {
    setSolo(soloKind === kind ? null : kind);
  }

  function setSolo(kind) {
    soloKind = kind || null;
    Array.prototype.forEach.call(chipsEl.querySelectorAll(".chip[data-kind]"), function (chip) {
      var active = !soloKind || chip.dataset.kind === soloKind;
      chip.classList.toggle("off", !active);
      chip.classList.toggle("active", !!soloKind && chip.dataset.kind === soloKind);
    });
    ORDER.forEach(function (k) {
      var group = document.getElementById("group-" + k);
      if (group) group.classList.toggle("hidden", !!soloKind && k !== soloKind);
      Array.prototype.forEach.call(pagesEl.querySelectorAll(".k-" + k), function (node) {
        node.classList.toggle("hidden", !!soloKind && k !== soloKind);
      });
    });
    var reset = chipsEl.querySelector(".chip-reset");
    if (reset) reset.hidden = !soloKind;
    if (!soloKind) return;
    var group = document.getElementById("group-" + soloKind);
    if (!group) return;
    group.open = true;
    var panel = document.querySelector(".panel");
    var scrolls = panel && panel.scrollHeight > panel.clientHeight + 4;
    if (scrolls) {
      var top = panel.scrollTop + group.getBoundingClientRect().top
        - panel.getBoundingClientRect().top - 8;
      if (panel.scrollTo) panel.scrollTo({ top: Math.max(0, top), behavior: "smooth" });
      else panel.scrollTop = Math.max(0, top);
    } else if (group.scrollIntoView) {
      group.scrollIntoView({ behavior: "smooth", block: "start" });
    }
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
      node.classList.remove("hidden");
      node.classList.add("on");
      current.push(node);
      if (!page) page = node.closest(".page");
    });
    /* The fact card also owns its grid cells; show them with its blocks. */
    (cellsByItem.get(entry.id) || []).forEach(function (node) {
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

  /* Open the first card that cites this block and bring it into view in the
     panel. The page pane has its own scroll, so this never moves the PDF. */
  function openCardFor(ref, flash) {
    var ids = refItems.get(ref) || [];
    if (!ids.length) return false;
    var entry = itemById.get(ids[0]);
    if (!entry) return false;
    var card = document.getElementById("item-" + entry.id);
    if (!card) return false;
    var group = card.closest("details.group");
    if (group) group.open = true;
    card.open = true;
    card.scrollIntoView({ behavior: "smooth", block: "center" });
    if (flash) {
      card.classList.remove("flash");
      void card.offsetWidth;
      card.classList.add("flash");
      window.setTimeout(function () { card.classList.remove("flash"); }, 1800);
    }
    return true;
  }

  /* The block list is rendered before the panel, so mark rows that have a card
     once refItems is complete. */
  function markRowsWithCards() {
    Array.prototype.forEach.call(
      document.querySelectorAll(".bl-row[data-ref]"),
      function (row) {
        var has = refItems.has(row.dataset.ref);
        row.classList.toggle("has-card", has);
        row.title = row.dataset.ref + (has ? " · open card" : " · no card");
      }
    );
  }

  function jumpToItem(ref) {
    if (!openCardFor(ref)) return;
    clearFocus();
    (boxesByRef.get(ref) || []).forEach(function (node) {
      node.classList.add("on");
      current.push(node);
    });
    pagesEl.classList.add("focusing");
    window.setTimeout(clearFocus, 2600);
  }

  /* A cell belongs to one fact card, not to every card that cites the block.
     Open that card and flash only its cells. */
  function showCellFact(cell) {
    var card = document.getElementById("item-" + cell.card);
    if (!card) return;
    clearFocus();
    (cellsByItem.get(cell.card) || []).forEach(function (node) {
      node.classList.add("on");
      current.push(node);
    });
    pagesEl.classList.add("focusing");
    var group = card.closest("details.group");
    if (group) group.open = true;
    card.open = true;
    card.scrollIntoView({ behavior: "smooth", block: "center" });
    card.classList.remove("flash");
    void card.offsetWidth;
    card.classList.add("flash");
    window.setTimeout(function () { card.classList.remove("flash"); }, 1800);
    window.setTimeout(clearFocus, 2600);
  }

  /* --------------------------------------------------------------- zoom */

  /* The page strip scrolls itself on wide screens, but below 1100px the whole
     document scrolls instead.  Anchoring must follow whichever is active, or
     a zoom that crosses the breakpoint lands on a different page. */
  function scrollRoot() {
    if (pagesEl.scrollHeight > pagesEl.clientHeight + 2) {
      return { win: false, scroll: pagesEl.scrollTop,
               top: pagesEl.getBoundingClientRect().top };
    }
    return { win: true, scroll: window.pageYOffset || 0, top: 0 };
  }

  function applyZoom() {
    /* Resizing pages changes their heights, so the content under the viewport
       top would otherwise slide.  Record the page and the point inside it that
       sit there, then move the active scroller by exactly the distance that
       point moved.  A delta works whichever element scrolls, including when a
       browser-zoom resize flips between the page pane and the window. */
    var before = scrollRoot();
    var pages = Array.prototype.slice.call(pagesEl.querySelectorAll(".page"));
    var anchor = null;
    pages.forEach(function (page) {
      if (anchor) return;
      var rect = page.getBoundingClientRect();
      if (rect.bottom <= before.top) return;
      anchor = {
        el: page,
        fraction: Math.max(0, Math.min(1, (before.top - rect.top) / Math.max(rect.height, 1))),
        rect: rect,
      };
    });

    var base = pagesEl.clientWidth || 800;
    var width = Math.round(base * zoom);
    pages.forEach(function (page) {
      page.style.width = width + "px";
    });

    if (anchor) {
      var after = scrollRoot();
      var rect = anchor.el.getBoundingClientRect();
      var shift = (rect.top - anchor.rect.top)
        + anchor.fraction * (rect.height - anchor.rect.height);
      var start = after.win ? (window.pageYOffset || 0) : pagesEl.scrollTop;
      var target = Math.max(0, start + shift);
      var setScroll = function () {
        if (after.win) {
          window.scrollTo(0, target);
        } else {
          pagesEl.scrollTop = target;
        }
      };
      setScroll();
      /* Re-assert after the browser settles any layout pass of its own. */
      if (window.requestAnimationFrame) window.requestAnimationFrame(setScroll);
    }
    if (zoomFit) {
      zoomFit.textContent = Math.round(zoom * 100) + "%";
      zoomFit.classList.toggle("off", zoom !== 1);
    }
    pagesEl.classList.toggle("zoomed", zoom !== 1);
    pagesEl.title = zoom === 1 ? "" :
      "drag to move · 0 to fit width";
    updatePanBar();
  }

  function updatePanBar() {
    if (!paneBar || !paneThumb) return;
    var overflow = pagesEl.scrollWidth - pagesEl.clientWidth;
    if (overflow <= 1) {
      paneBar.hidden = true;
      return;
    }
    paneBar.hidden = false;
    var track = paneBar.clientWidth;
    var width = Math.max(28, Math.round(track * pagesEl.clientWidth / pagesEl.scrollWidth));
    var left = Math.round((track - width) * pagesEl.scrollLeft / overflow);
    paneThumb.style.width = width + "px";
    paneThumb.style.marginLeft = left + "px";
  }

  function initPanBar() {
    if (!paneBar || !paneThumb) return;
    var drag = null;

    paneThumb.addEventListener("pointerdown", function (event) {
      event.preventDefault();
      drag = { x: event.clientX, left: pagesEl.scrollLeft };
      paneThumb.classList.add("dragging");
      if (paneThumb.setPointerCapture) {
        try { paneThumb.setPointerCapture(event.pointerId); } catch (err) { /* gone */ }
      }
    });

    paneThumb.addEventListener("pointermove", function (event) {
      if (!drag) return;
      var overflow = pagesEl.scrollWidth - pagesEl.clientWidth;
      var travel = paneBar.clientWidth - paneThumb.offsetWidth;
      if (!travel) return;
      pagesEl.scrollLeft = drag.left + (event.clientX - drag.x) / travel * overflow;
    });

    function stop() {
      drag = null;
      paneThumb.classList.remove("dragging");
    }
    paneThumb.addEventListener("pointerup", stop);
    paneThumb.addEventListener("pointercancel", stop);

    paneBar.addEventListener("pointerdown", function (event) {
      if (event.target === paneThumb) return;
      var rect = paneBar.getBoundingClientRect();
      var ratio = Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width));
      pagesEl.scrollLeft = ratio * (pagesEl.scrollWidth - pagesEl.clientWidth);
    });

    pagesEl.addEventListener("scroll", updatePanBar, { passive: true });
  }

  function initDragPan() {
    var drag = null;
    var swallowClick = false;

    pagesEl.addEventListener("pointerdown", function (event) {
      if (zoom === 1 || event.button !== 0) return;
      drag = {
        x: event.clientX,
        y: event.clientY,
        left: pagesEl.scrollLeft,
        top: pagesEl.scrollTop,
        moved: false,
      };
    });

    pagesEl.addEventListener("pointermove", function (event) {
      if (!drag) return;
      var dx = event.clientX - drag.x;
      var dy = event.clientY - drag.y;
      if (!drag.moved) {
        if (Math.abs(dx) + Math.abs(dy) < 5) return;
        drag.moved = true;
        pagesEl.classList.add("dragging");
        if (pagesEl.setPointerCapture) {
          try { pagesEl.setPointerCapture(event.pointerId); } catch (err) { /* gone */ }
        }
      }
      event.preventDefault();
      pagesEl.scrollLeft = drag.left - dx;
      pagesEl.scrollTop = drag.top - dy;
    });

    function stop(event) {
      if (!drag) return;
      var moved = drag.moved;
      drag = null;
      pagesEl.classList.remove("dragging");
      if (event && pagesEl.releasePointerCapture && event.pointerId != null) {
        try { pagesEl.releasePointerCapture(event.pointerId); } catch (err) { /* gone */ }
      }
      if (moved) {
        swallowClick = true;
        window.setTimeout(function () { swallowClick = false; }, 60);
      }
    }

    pagesEl.addEventListener("pointerup", stop);
    pagesEl.addEventListener("pointercancel", stop);
    pagesEl.addEventListener("lostpointercapture", stop);

    /* A drag that ends on a block must not also open its card. */
    pagesEl.addEventListener("click", function (event) {
      if (!swallowClick) return;
      swallowClick = false;
      event.preventDefault();
      event.stopPropagation();
    }, true);
  }

  function setZoom(value) {
    zoom = Math.max(0.5, Math.min(1.8, Math.round(value * 100) / 100));
    applyZoom();
  }

  document.getElementById("zoom-in").addEventListener("click", function () {
    setZoom(zoom + 0.15);
  });
  document.getElementById("zoom-out").addEventListener("click", function () {
    setZoom(zoom - 0.15);
  });
  if (zoomFit) {
    zoomFit.addEventListener("click", function () { setZoom(1); });
  }

  document.addEventListener("keydown", function (event) {
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    var tag = (event.target.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select" ||
        event.target.isContentEditable) return;
    if (event.key === "+" || event.key === "=") {
      event.preventDefault();
      setZoom(zoom + 0.15);
    } else if (event.key === "-" || event.key === "_") {
      event.preventDefault();
      setZoom(zoom - 0.15);
    } else if (event.key === "0") {
      event.preventDefault();
      setZoom(1);
    }
  });

  /* ----------------------------------------------------------- navigation */

  function setHash(hash) {
    try {
      history.replaceState(null, "", hash);
    } catch (err) {
      try { location.replace(hash); } catch (e) { location.hash = hash; }
    }
  }

  function flashPage(section) {
    section.classList.remove("flash");
    void section.offsetWidth;
    section.classList.add("flash");
    window.setTimeout(function () { section.classList.remove("flash"); }, 1600);
  }

  function gotoPage(value) {
    var total = data.pages.length;
    var n = parseInt(value, 10);
    if (!n || n < 1) n = 1;
    if (n > total) n = total;
    var section = document.getElementById("p" + n);
    if (!section) return;
    var top = section.getBoundingClientRect().top -
      pagesEl.getBoundingClientRect().top + pagesEl.scrollTop - 10;
    if (pagesEl.scrollTo) {
      pagesEl.scrollTo({ top: Math.max(0, top), behavior: "smooth" });
    } else {
      pagesEl.scrollTop = Math.max(0, top);
    }
    flashPage(section);
    if (pageJump) {
      pageJump.value = String(n);
      pageJump.dataset.page = String(n);
    }
    setHash("#p" + n);
  }

  if (pageJump) {
    var jumpTimer = 0;
    pageJump.max = String(data.pages.length);
    pageJump.dataset.page = "1";
    pageJump.addEventListener("focus", function () { pageJump.select(); });
    pageJump.addEventListener("input", function () {
      window.clearTimeout(jumpTimer);
      if (!pageJump.value) return;
      jumpTimer = window.setTimeout(function () {
        gotoPage(pageJump.value);
      }, 450);
    });
    pageJump.addEventListener("keydown", function (event) {
      if (event.key === "Enter") {
        event.preventDefault();
        window.clearTimeout(jumpTimer);
        gotoPage(pageJump.value);
      }
    });
    pageJump.addEventListener("change", function () {
      window.clearTimeout(jumpTimer);
      if (pageJump.value) gotoPage(pageJump.value);
    });
    pageJump.addEventListener("blur", function () {
      if (!pageJump.value) pageJump.value = pageJump.dataset.page || "1";
    });
  }

  function initPageTracker() {
    if (!pageJump || !("IntersectionObserver" in window)) return;
    var observer = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (!entry.isIntersecting) return;
        if (document.activeElement === pageJump) return;
        var page = entry.target.id.replace(/^p/, "");
        pageJump.value = page;
        pageJump.dataset.page = page;
      });
    }, { root: pagesEl, rootMargin: "-50% 0px -49% 0px", threshold: 0 });
    Array.prototype.forEach.call(pagesEl.querySelectorAll(".page"), function (page) {
      observer.observe(page);
    });
  }

  function openFromHash() {
    var hash = location.hash || "";
    var pageMatch = /^#p(\d+)$/.exec(hash);
    if (pageMatch) {
      var section = document.getElementById("p" + pageMatch[1]);
      if (section) flashPage(section);
      return;
    }
    var itemMatch = /^#item-(.+)$/.exec(hash);
    if (!itemMatch) return;
    var id = itemMatch[1];
    try { id = decodeURIComponent(id); } catch (err) { /* keep raw */ }
    var card = document.getElementById("item-" + id);
    if (!card) return;
    var group = card.closest("details.group");
    if (group) group.open = true;
    card.open = true;
    card.scrollIntoView({ behavior: "smooth", block: "center" });
  }

  /* ----------------------------------------------------------- confidence */

  function wireConfidence() {
    var row = document.getElementById("row-confidence");
    if (!confidenceToggle) return;
    var low = allBlocks.filter(function (block) {
      return block.method === "ocr" && block.score != null && block.score < CONF_LOW;
    }).length;
    if (!low) {
      if (row) row.hidden = true;
      return;
    }
    confidenceToggle.title = "highlight low-confidence OCR blocks: " + low +
      " below 30%, amber 30–60%";
    confidenceToggle.addEventListener("change", function () {
      var on = confidenceToggle.checked;
      document.body.classList.toggle("lens-conf", on);
      if (lensLegend) lensLegend.hidden = !on;
      if (on && blocksToggle && !blocksToggle.checked) {
        blocksToggle.checked = true;
        syncBlocks();
      }
    });
  }

  var blocksToggle = document.getElementById("opt-blocks");
  var evidenceToggle = document.getElementById("opt-evidence");
  var nativeToggle = document.getElementById("opt-native");
  var ocrToggle = document.getElementById("opt-ocr");
  var orderToggle = document.getElementById("opt-order");
  var tablesToggle = document.getElementById("opt-tables");
  var framesToggle = document.getElementById("opt-frames");
  var cellsToggle = document.getElementById("opt-cells");
  var cellLegend = document.getElementById("cell-legend");
  if (cellLegend && data.cellEvidence) cellLegend.hidden = false;

  function syncBlocks() {
    pagesEl.classList.toggle("show-blocks", !!(blocksToggle && blocksToggle.checked));
  }
  function syncEvidence() {
    if (evidenceToggle) pagesEl.classList.toggle("hide-evidence", !evidenceToggle.checked);
  }
  function syncNative() {
    if (nativeToggle) pagesEl.classList.toggle("hide-native", !nativeToggle.checked);
  }
  function syncOcr() {
    if (ocrToggle) pagesEl.classList.toggle("hide-ocr", !ocrToggle.checked);
  }
  function syncOrder() {
    pagesEl.classList.toggle("show-order", !!(orderToggle && orderToggle.checked));
  }
  function syncTables() {
    if (tablesToggle) pagesEl.classList.toggle("hide-tables", !tablesToggle.checked);
    syncGrids();
  }
  function syncFrames() {
    if (framesToggle) pagesEl.classList.toggle("hide-frames", !framesToggle.checked);
    syncGrids();
  }
  function syncCells() {
    if (cellsToggle) pagesEl.classList.toggle("hide-cells", !cellsToggle.checked);
  }
  function syncGrids() {
    var tablesOn = !tablesToggle || tablesToggle.checked;
    var framesOn = !framesToggle || framesToggle.checked;
    pagesEl.classList.toggle("show-grids", tablesOn || framesOn);
  }

  if (blocksToggle) blocksToggle.addEventListener("change", syncBlocks);
  if (evidenceToggle) evidenceToggle.addEventListener("change", syncEvidence);
  if (nativeToggle) nativeToggle.addEventListener("change", syncNative);
  if (ocrToggle) ocrToggle.addEventListener("change", syncOcr);
  if (orderToggle) {
    orderToggle.addEventListener("change", function () {
      syncOrder();
      pop.hidden = true;
    });
  }
  if (tablesToggle) tablesToggle.addEventListener("change", syncTables);
  if (framesToggle) framesToggle.addEventListener("change", syncFrames);
  if (cellsToggle) cellsToggle.addEventListener("change", syncCells);

  var layoutMenu = document.getElementById("layout-menu");
  if (layoutMenu) {
    document.addEventListener("click", function (event) {
      if (layoutMenu.open && !layoutMenu.contains(event.target)) layoutMenu.open = false;
    });
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape") layoutMenu.open = false;
    });
  }

  popClose.addEventListener("click", function () { pop.hidden = true; });
  popCard.addEventListener("click", function () {
    var ref = popCard.dataset.ref;
    if (!ref) return;
    pop.hidden = true;
    jumpToItem(ref);
  });
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape") pop.hidden = true;
  });
  document.addEventListener("click", function (event) {
    if (!pop.hidden && !pop.contains(event.target)) pop.hidden = true;
  });
  window.addEventListener("scroll", function (event) {
    if (!pop.contains(event.target)) pop.hidden = true;
  }, true);

  searchEl.addEventListener("input", runSearch);
  searchEl.addEventListener("focus", function () {
    if (searchEl.value.trim()) runSearch();
  });
  searchEl.addEventListener("keydown", function (event) {
    if (event.key === "Escape") {
      searchEl.value = "";
      searchResults.hidden = true;
      searchEl.blur();
    }
  });
  document.addEventListener("click", function (event) {
    if (!searchWrap.contains(event.target)) searchResults.hidden = true;
  });
  document.addEventListener("keydown", function (event) {
    if (event.key !== "/" || /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName)) return;
    event.preventDefault();
    searchEl.focus();
  });

  var bookLink = document.getElementById("workbook");
  if (bookLink && data.workbook && data.workbook.file) {
    bookLink.hidden = false;
    bookLink.href = data.workbook.file;
    bookLink.title = "download the workbook with template sheets only";
  }

  var fullLink = document.getElementById("workbook-full");
  if (fullLink && data.workbook && data.workbook.full) {
    fullLink.hidden = false;
    fullLink.href = data.workbook.full;
    fullLink.title = "download the workbook with audit sheets";
  }

  var previewLink = document.getElementById("workbook-preview");
  if (previewLink && data.workbook && data.workbook.preview) {
    previewLink.hidden = false;
    previewLink.href = data.workbook.preview;
    previewLink.title = "read workbook.xlsx directly, without Excel";
  }
  window.addEventListener("resize", applyZoom);

  /* --------------------------------------------------------------- boot */

  renderPages();
  var hasTables = (data.pages || []).some(function (page) {
    return (page.tableGrids || []).some(function (grid) { return !grid.sheet_frame; });
  });
  var hasFrames = (data.pages || []).some(function (page) {
    return (page.tableGrids || []).some(function (grid) { return grid.sheet_frame; });
  });
  var hasNative = allBlocks.some(function (block) { return block.method !== "ocr"; });
  var hasOcr = allBlocks.some(function (block) { return block.method === "ocr"; });
  var rowTables = document.getElementById("row-tables");
  var rowFrames = document.getElementById("row-frames");
  var rowNative = document.getElementById("row-native");
  var rowOcr = document.getElementById("row-ocr");
  if (!hasTables) {
    if (rowTables) rowTables.hidden = true;
    if (tablesToggle) tablesToggle.checked = false;
  }
  if (!hasFrames) {
    if (rowFrames) rowFrames.hidden = true;
    if (framesToggle) framesToggle.checked = false;
  }
  if (!hasNative) {
    if (rowNative) rowNative.hidden = true;
    if (nativeToggle) nativeToggle.checked = false;
  }
  if (!hasOcr) {
    if (rowOcr) rowOcr.hidden = true;
    if (ocrToggle) ocrToggle.checked = false;
  }
  syncBlocks();
  syncEvidence();
  syncNative();
  syncOcr();
  syncOrder();
  syncTables();
  syncFrames();
  renderPanel();
  markRowsWithCards();
  wireOrderNumbers();
  initCoverage();
  initPanBar();
  applyZoom();
  initDragPan();
  initPageTracker();
  openFromHash();
  wireConfidence();
})();
