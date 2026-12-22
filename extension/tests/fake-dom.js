// Just enough of a Document for the code that only builds or reads a little.

const escape = (text) => text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

function node(tag) {
  return {
    tag,
    attributes: {},
    children: [],
    appendChild(child) {
      this.children.push(child);
      return child;
    },
    setAttribute(name, value) {
      this.attributes[name] = value;
    },
    set textContent(value) {
      this.children = [{ text: String(value) }];
    },
    set innerHTML(value) {
      throw new Error("innerHTML must not be used");
    },
  };
}

const builder = {
  createElement: node,
  createTextNode: (text) => ({ text }),
  createDocumentFragment: () => node(""),
};

// What the built tree would serialise to, with text escaped, so a test can tell
// an element from text that merely looks like one.
function toHtml(n) {
  if (n.text !== undefined) return escape(n.text);
  const inner = n.children.map(toHtml).join("");
  if (!n.tag) return inner;
  const attributes = Object.entries(n.attributes).map(([k, v]) => ` ${k}="${v}"`).join("");
  return `<${n.tag}${attributes}>${inner}</${n.tag}>`;
}

// An element with attributes and text, and a page that finds them by selector.
const element = (attributes = {}, textContent = "") => ({
  textContent,
  getAttribute: (name) => (name in attributes ? attributes[name] : null),
});

const page = ({ one = {}, all = {}, title = "" } = {}) => ({
  title,
  querySelector: (selector) => one[selector] || null,
  querySelectorAll: (selector) => all[selector] || [],
});

module.exports = { builder, toHtml, element, page };
