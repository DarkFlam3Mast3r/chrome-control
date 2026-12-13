// Chrome serializes this fixed adapter into the document that owns the editor.
// Only Monaco's public text APIs are needed. No keyboard shortcuts or Run actions.
export function editMonaco(action, expectedUrl, uri, value) {
  if (action !== "fill" && action !== "check") return { error: "UNKNOWN_ACTION" };
  if (window !== window.top || location.href !== expectedUrl) return { error: "PAGE_CHANGED" };
  const service = globalThis.monaco?.editor;
  if (typeof service?.getEditors !== "function") return { error: "EDITOR_UNAVAILABLE" };
  const roots = [...document.querySelectorAll(".monaco-editor[data-uri]")]
    .filter(node => node.getAttribute("data-uri") === uri);
  if (!roots.length) return { error: "STALE_REF" };
  if (roots.length !== 1) return { error: "AMBIGUOUS_EDITOR" };
  const [root] = roots;
  const editors = service.getEditors().filter(editor => editor.getDomNode() === root);
  if (editors.length !== 1) return { error: "EDITOR_UNAVAILABLE" };
  const [editor] = editors;
  const model = editor.getModel();
  if (!model || model.isDisposed() || model.uri.toString() !== uri || !root.isConnected ||
      !root.getClientRects().length || root.closest("[hidden], [inert], [aria-hidden='true']")) {
    return { error: "STALE_REF" };
  }
  const normalize = text => text.replace(/\r\n?/g, "\n");
  const matches = () => normalize(model.getValue()) === normalize(value);
  if (action === "check") return { matched: matches() };
  const options = editor.getRawOptions();
  if (options.readOnly || options.domReadOnly || root.closest("[aria-readonly='true']") ||
      root.querySelector("textarea.inputarea[readonly]")) return { error: "EDITOR_READ_ONLY" };
  if (matches()) return { matched: true };
  editor.pushUndoStop();
  const applied = editor.executeEdits("chrome-control", [{
    range: model.getFullModelRange(), text: value, forceMoveMarkers: true
  }]);
  if (!applied) return { error: "EDITOR_REJECTED" };
  if (!root.isConnected || model.isDisposed() || editor.getModel() !== model) return { matched: false };
  editor.pushUndoStop();
  return { matched: matches() };
}
