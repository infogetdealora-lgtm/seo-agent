/* Show an assistant answer formatted instead of printing its markdown marks.
   Live on 8 December the chat answered with **schema_text_mismatch** and the
   person saw the asterisks. Everything is escaped first, then a small fixed
   set of marks becomes elements, so an answer can never inject markup. */
(function () {
  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }
  function md(text) {
    var t = esc(text);
    t = t.replace(/```([\s\S]*?)```/g, function (_m, c) {
      return '<pre><code>' + c.replace(/^\n+|\n+$/g, '') + '</code></pre>';
    });
    t = t.replace(/`([^`\n]+)`/g, '<code>$1</code>');
    t = t.replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>');
    t = t.replace(/__([^_\n]+)__/g, '<strong>$1</strong>');
    t = t.replace(/(^|[\s(])\*([^*\n]+)\*/g, '$1<em>$2</em>');
    t = t.replace(/^\s{0,3}#{1,6}\s*(.+)$/gm, '<strong>$1</strong>');
    t = t.replace(/^\s*[-*•]\s+/gm, '• ');
    t = t.replace(/\n/g, '<br>');
    return t;
  }
  window.zuhoorMd = md;
})();
