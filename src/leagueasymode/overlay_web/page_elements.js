/** The elements the post-game window is built from: everything goes on the page as text. */
const SVG_NAMESPACE = "http://www.w3.org/2000/svg";
/** Return a part of a drawing, with its attributes. */
export function svgElement(name, attributes) {
    const element = document.createElementNS(SVG_NAMESPACE, name);
    for (const [attribute, value] of Object.entries(attributes)) {
        element.setAttribute(attribute, String(value));
    }
    return element;
}
/** Return an element of a class, empty for none, with its text. */
export function htmlElement(name, className, text) {
    const element = document.createElement(name);
    if (className !== "") {
        element.className = className;
    }
    if (text !== undefined) {
        element.textContent = text;
    }
    return element;
}
/** Return a card of the page under its title. */
export function sectionElement(title, ...children) {
    const section = htmlElement("section", "summary-section");
    section.append(htmlElement("h2", "", title), ...children);
    return section;
}
