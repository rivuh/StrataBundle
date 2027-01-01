// A small, safe Markdown renderer: everything is HTML-escaped first, then a
// known set of constructs is turned into tags. No raw HTML from the model
// ever reaches the page.
(function () {
  "use strict";

  function esc(s) {
    return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  // inline: code spans are pulled out first so nothing inside them is touched
  function inline(text) {
    const codes = [];
    let s = text.replace(/`([^`\n]+)`/g, (_, c) => {
      codes.push("<code>" + esc(c) + "</code>");
      return "\u0000" + (codes.length - 1) + "\u0000";
    });
    s = esc(s);
    // links: [text](http...) only http(s) and mailto
    s = s.replace(/\[([^\]\n]+)\]\(((?:https?:\/\/|mailto:)[^\s)]+)\)/g,
      (_, t, u) => '<a href="' + u + '" target="_blank" rel="noopener noreferrer">' + t + "</a>");
    s = s.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
    s = s.replace(/__([^_\n]+)__/g, "<strong>$1</strong>");
    s = s.replace(/(^|[^*\w])\*([^*\n]+)\*(?!\w)/g, "$1<em>$2</em>");
    s = s.replace(/(^|[^_\w])_([^_\n]+)_(?!\w)/g, "$1<em>$2</em>");
    s = s.replace(/~~([^~\n]+)~~/g, "<del>$1</del>");
    s = s.replace(/\u0000(\d+)\u0000/g, (_, i) => codes[+i]);
    return s;
  }

  function isTableSep(line) {
    return /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$/.test(line);
  }
  function cells(line) {
    let l = line.trim();
    if (l.startsWith("|")) l = l.slice(1);
    if (l.endsWith("|")) l = l.slice(0, -1);
    return l.split("|").map((c) => c.trim());
  }

  function render(src) {
    const lines = (src || "").replace(/\r\n?/g, "\n").split("\n");
    const out = [];
    let i = 0;
    let para = [];

    const flushPara = () => {
      if (para.length) { out.push("<p>" + inline(para.join("\n")).replace(/\n/g, "<br>") + "</p>"); para = []; }
    };

    while (i < lines.length) {
      const line = lines[i];

      // fenced code (an unclosed fence while streaming runs to the end)
      const fence = line.match(/^\s*(```+|~~~+)\s*([\w+#.-]*)\s*$/);
      if (fence) {
        flushPara();
        const mark = fence[1];
        const lang = fence[2];
        const buf = [];
        i++;
        while (i < lines.length && !lines[i].trim().startsWith(mark)) { buf.push(lines[i]); i++; }
        i++;
        out.push('<div class="code"><div class="code-head"><span>' + esc(lang || "code") +
                 '</span><button type="button" class="copy-code">Copy</button></div><pre><code>' +
                 esc(buf.join("\n")) + "</code></pre></div>");
        continue;
      }

      if (/^\s*$/.test(line)) { flushPara(); i++; continue; }

      const h = line.match(/^(#{1,6})\s+(.*)$/);
      if (h) {
        flushPara();
        const lvl = Math.min(h[1].length + 1, 6); // the page owns h1
        out.push("<h" + lvl + ">" + inline(h[2]) + "</h" + lvl + ">");
        i++; continue;
      }

      if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) { flushPara(); out.push("<hr>"); i++; continue; }

      if (/^\s*>/.test(line)) {
        flushPara();
        const buf = [];
        while (i < lines.length && /^\s*>/.test(lines[i])) { buf.push(lines[i].replace(/^\s*>\s?/, "")); i++; }
        out.push("<blockquote>" + render(buf.join("\n")) + "</blockquote>");
        continue;
      }

      if (line.includes("|") && i + 1 < lines.length && isTableSep(lines[i + 1])) {
        flushPara();
        const head = cells(line);
        i += 2;
        let t = '<div class="table"><table><thead><tr>' + head.map((c) => "<th>" + inline(c) + "</th>").join("") + "</tr></thead><tbody>";
        while (i < lines.length && lines[i].includes("|") && lines[i].trim()) {
          t += "<tr>" + cells(lines[i]).map((c) => "<td>" + inline(c) + "</td>").join("") + "</tr>";
          i++;
        }
        out.push(t + "</tbody></table></div>");
        continue;
      }

      const li = line.match(/^(\s*)([-*+]|\d+[.)])\s+(.*)$/);
      if (li) {
        flushPara();
        const ordered = /\d/.test(li[2]);
        const tag = ordered ? "ol" : "ul";
        const start = ordered ? parseInt(li[2], 10) : 1;
        const items = [];
        while (i < lines.length) {
          const m = lines[i].match(/^(\s*)([-*+]|\d+[.)])\s+(.*)$/);
          if (m && (/\d/.test(m[2]) === ordered || m[1].length > 0)) {
            if (m[1].length >= 2 && items.length) items[items.length - 1].push(lines[i].trim());
            else items.push([m[3]]);
            i++;
          } else if (items.length && /^\s{2,}\S/.test(lines[i])) {
            items[items.length - 1].push(lines[i].trim()); i++;
          } else break;
        }
        const startAttr = ordered && start !== 1 ? ' start="' + start + '"' : "";
        out.push("<" + tag + startAttr + ">" + items.map((it) => {
          const [first, ...rest] = it;
          return "<li>" + inline(first) + (rest.length ? render(rest.join("\n")) : "") + "</li>";
        }).join("") + "</" + tag + ">");
        continue;
      }

      para.push(line);
      i++;
    }
    flushPara();
    return out.join("");
  }

  window.MD = { render, esc };
})();
