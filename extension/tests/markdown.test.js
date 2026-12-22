const test = require("node:test");
const assert = require("node:assert/strict");

const markdown = require("../lib/markdown.js");
const { builder, toHtml } = require("./fake-dom.js");

const html = (source) => toHtml(markdown.render(builder, source));

test("bold, italic and inline code", () => {
  assert.equal(
    html("**Calculator policy** is *strict*, use `TI 30`."),
    "<p><strong>Calculator policy</strong> is <em>strict</em>, use <code>TI 30</code>.</p>"
  );
});

test("a bullet list with one nested level", () => {
  assert.equal(
    html("- **Chapter exams:** none\n  - except `a*b*c`\n- Final"),
    "<ul><li><strong>Chapter exams:</strong> none<ul><li>except <code>a*b*c</code></li></ul></li><li>Final</li></ul>"
  );
});

test("a numbered list keeps its start and survives blank lines", () => {
  assert.equal(html("3. Three\n\n4. Four"), '<ol start="3"><li>Three</li><li>Four</li></ol>');
});

test("tables and headings", () => {
  assert.equal(
    html("## Grading\n| Item | Weight |\n|---|:--:|\n| Final | **30** |"),
    "<p><strong>Grading</strong></p><table><tr><th>Item</th><th>Weight</th></tr>" +
      "<tr><td>Final</td><td><strong>30</strong></td></tr></table>"
  );
});

test("file names are not italic", () => {
  assert.equal(html("Submit my_lab_one.c"), "<p>Submit my_lab_one.c</p>");
});

test("hostile markup stays text and links are never links", () => {
  const out = html(
    '<img src=x onerror=alert(1)> <script>alert(2)</script> [click](javascript:alert(3)) ' +
      "![x](data:text/html,boo) [site](https://example.edu/a)"
  );
  assert.ok(out.includes("&lt;img src=x onerror=alert(1)&gt;"));
  assert.ok(out.includes("&lt;script&gt;"));
  assert.ok(!/<(img|script|a)\b/.test(out));
  assert.ok(!out.includes("javascript:"));
  assert.ok(out.includes("site (https://example.edu/a)"));
  assert.ok(html("**<b>hi</b>**").includes("<strong>&lt;b&gt;hi&lt;/b&gt;</strong>"));
});

test("every prefix of a streaming answer renders", () => {
  const answer = "## A\n**Bold** and *it* `co` [l](https://x.y)\n\n- one\n  - two\n| a | b |\n|--|--|\n| 1 | 2 |";
  for (let end = 0; end <= answer.length; end += 1) {
    assert.doesNotThrow(() => html(answer.slice(0, end)), answer.slice(0, end));
  }
  assert.equal(html("**Calcul"), "<p>**Calcul</p>");
});
