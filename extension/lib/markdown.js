// The little markdown a model writes, turned into DOM nodes.
//
// Answers are text from a model that has read a document somebody else wrote, so
// nothing here goes through innerHTML: every piece of it is set as text on an
// element this file creates. Links stay text. It runs again on every token, so
// half finished markup has to come out as something sensible.

(function (root) {
  "use strict";

  // Code first, so markup inside it is left alone. Underscores only count at
  // word edges, or file_names_like_this would turn italic.
  const INLINE =
    /`([^`\n]+)`|\*\*(?=\S)([\s\S]*?\S)\*\*|(?<!\w)__(?=\S)([\s\S]*?\S)__(?!\w)|\*(?=[^\s*])([^*\n]*?[^\s*])\*|(?<!\w)_(?=[^\s_])([^_\n]*?[^\s_])_(?!\w)|!?\[([^\]\n]*)\]\(([^)\s]*)\)/;
  const LIST_ITEM = /^(\s*)([-*+]|\d{1,3}[.)])\s+(.*)$/;
  const HEADING = /^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$/;
  const TABLE_ROW = /^\s*\|.*\|\s*$/;
  const TABLE_RULE = /^\s*\|[\s:|-]+\|?\s*$/;

  function inline(doc, parent, text) {
    let rest = text;
    while (rest) {
      const match = INLINE.exec(rest);
      if (!match) break;
      const [whole, code, boldStar, boldLine, italicStar, italicLine, label, url] = match;
      if (match.index > 0) parent.appendChild(doc.createTextNode(rest.slice(0, match.index)));

      if (code !== undefined) {
        const node = doc.createElement("code");
        node.textContent = code;
        parent.appendChild(node);
      } else if (label !== undefined) {
        // Only a web address is worth showing, and never as something to click.
        const shown = /^https?:\/\//i.test(url) && url !== label ? `${label} (${url})` : label;
        parent.appendChild(doc.createTextNode(shown));
      } else {
        const bold = boldStar ?? boldLine;
        const node = doc.createElement(bold !== undefined ? "strong" : "em");
        inline(doc, node, bold ?? italicStar ?? italicLine);
        parent.appendChild(node);
      }
      rest = rest.slice(match.index + whole.length);
    }
    if (rest) parent.appendChild(doc.createTextNode(rest));
  }

  const cells = (line) => line.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());

  function table(doc, rows) {
    const element = doc.createElement("table");
    const headed = rows.length > 1 && TABLE_RULE.test(rows[1]);
    rows.forEach((line, index) => {
      if (headed && index === 1) return;
      const row = doc.createElement("tr");
      for (const value of cells(line)) {
        const cell = doc.createElement(headed && index === 0 ? "th" : "td");
        inline(doc, cell, value);
        row.appendChild(cell);
      }
      element.appendChild(row);
    });
    return element;
  }

  function render(doc, source) {
    const out = doc.createDocumentFragment();
    const lines = String(source || "").replace(/\r\n?/g, "\n").split("\n");
    let paragraph = null;
    let list = null; // { element, ordered, indent, last, nested }

    const end = () => {
      paragraph = null;
      list = null;
    };

    for (let i = 0; i < lines.length; i += 1) {
      const line = lines[i];

      if (!line.trim()) {
        // A blank line between items does not end a list.
        if (!(list && LIST_ITEM.test(lines[i + 1] || ""))) end();
        continue;
      }

      if (TABLE_ROW.test(line)) {
        end();
        const rows = [];
        while (i < lines.length && TABLE_ROW.test(lines[i])) rows.push(lines[i++]);
        i -= 1;
        out.appendChild(table(doc, rows));
        continue;
      }

      const heading = HEADING.exec(line);
      if (heading) {
        end();
        const node = doc.createElement("p");
        const strong = doc.createElement("strong");
        inline(doc, strong, heading[1]);
        node.appendChild(strong);
        out.appendChild(node);
        continue;
      }

      const item = LIST_ITEM.exec(line);
      if (item) {
        paragraph = null;
        const [, spaces, marker, text] = item;
        const ordered = /\d/.test(marker);
        const node = doc.createElement("li");
        inline(doc, node, text);

        if (list && spaces.length >= list.indent + 2 && list.last) {
          if (!list.nested) {
            list.nested = doc.createElement(ordered ? "ol" : "ul");
            list.last.appendChild(list.nested);
          }
          list.nested.appendChild(node);
          continue;
        }

        if (!list || list.ordered !== ordered) {
          const element = doc.createElement(ordered ? "ol" : "ul");
          const start = parseInt(marker, 10);
          if (ordered && start > 1) element.setAttribute("start", String(start));
          out.appendChild(element);
          list = { element, ordered, indent: spaces.length };
        }
        list.element.appendChild(node);
        list.last = node;
        list.nested = null;
        continue;
      }

      // An indented line carries on the item above it.
      if (list && /^\s{2,}/.test(line)) {
        list.last.appendChild(doc.createTextNode(" "));
        inline(doc, list.last, line.trim());
        continue;
      }

      list = null;
      if (paragraph) {
        paragraph.appendChild(doc.createElement("br"));
      } else {
        paragraph = doc.createElement("p");
        out.appendChild(paragraph);
      }
      inline(doc, paragraph, line.trim());
    }

    return out;
  }

  const api = { render };

  root.SyllabusAI = Object.assign(root.SyllabusAI || {}, { markdown: api });

  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this);
