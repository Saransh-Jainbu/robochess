// RoboChess piece set: original, minimal Staunton-style silhouettes (viewBox 0 0 100 100).
// Each piece is a list of shapes; "detail" shapes are drawn in the contrast colour.
(function () {
  const base = '<rect x="22" y="80" width="56" height="11" rx="4"/>';
  const shapes = {
    p: base +
      '<path d="M38 50 C38 62 32 72 29 80 H71 C68 72 62 62 62 50 Z"/>' +
      '<ellipse cx="50" cy="49" rx="15" ry="4.5"/>' +
      '<circle cx="50" cy="32" r="13"/>',
    r: base +
      '<path d="M34 42 H66 L64 80 H36 Z"/>' +
      '<rect x="30" y="38" width="40" height="7" rx="2"/>' +
      '<path d="M28 16 h10 v8 h7 v-8 h10 v8 h7 v-8 h10 v22 h-44 z"/>' +
      '<path class="detail" d="M36 60 H64" fill="none"/>',
    b: base +
      '<path d="M40 54 C40 64 34 72 30 80 H70 C66 72 60 64 60 54 Z"/>' +
      '<ellipse cx="50" cy="52" rx="15" ry="4.5"/>' +
      '<path d="M50 12 C65 24 67 38 61 50 H39 C33 38 35 24 50 12 Z"/>' +
      '<circle cx="50" cy="10" r="4.5"/>' +
      '<path class="detail" d="M55 24 L46 36" fill="none"/>',
    n: base +
      '<path d="M37 80 C36 67 41 59 48 53 C41 55 33 59 27 57 C22 55 21 49 25 45 L43 29 ' +
      'C45 23 50 18 55 16 L57 9 L62 17 C72 23 77 37 75 53 C74 64 71 72 69 80 Z"/>' +
      '<circle class="detail-fill" cx="51" cy="31" r="3.2"/>' +
      '<path class="detail" d="M62 23 C68 32 70 44 68 58" fill="none"/>',
    q: base +
      '<path d="M35 64 C35 72 31 76 28 80 H72 C69 76 65 72 65 64 Z"/>' +
      '<rect x="31" y="58" width="38" height="7" rx="3"/>' +
      '<path d="M31 60 L24 31 L34 46 L37 24 L44 44 L50 20 L56 44 L63 24 L66 46 L76 31 L69 60 Z"/>' +
      '<circle cx="24" cy="28" r="4.5"/><circle cx="37" cy="21" r="4.5"/>' +
      '<circle cx="50" cy="16" r="4.5"/><circle cx="63" cy="21" r="4.5"/>' +
      '<circle cx="76" cy="28" r="4.5"/>',
    k: base +
      '<path d="M36 63 C36 71 32 76 28 80 H72 C68 76 64 71 64 63 Z"/>' +
      '<rect x="33" y="57" width="34" height="7" rx="3"/>' +
      '<path d="M30 41 C30 30 39 26 50 28 C61 26 70 30 70 41 C70 49 64 54 62 58 H38 C36 54 30 49 30 41 Z"/>' +
      '<rect x="46.5" y="6" width="7" height="22" rx="1.5"/>' +
      '<rect x="40" y="11" width="20" height="7" rx="1.5"/>' +
      '<path class="detail" d="M38 45 H62" fill="none"/>',
  };

  // symbol: 'P' white pawn, 'p' black pawn, etc.
  window.pieceSVG = function (symbol) {
    const white = symbol === symbol.toUpperCase();
    const body = shapes[symbol.toLowerCase()];
    return `<svg viewBox="0 0 100 100" class="pc-svg ${white ? "pw" : "pb"}" aria-hidden="true">${body}</svg>`;
  };

  window.PIECE_NAMES = { p: "pawn", n: "knight", b: "bishop", r: "rook", q: "queen", k: "king" };
})();
