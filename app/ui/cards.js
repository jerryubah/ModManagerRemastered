/* Title cards: the picture a mod gets when no picture of it could be found.
   Each one is drawn from the mod's own name, so a mod always gets the same card and no two
   mods share one: a dusk landscape in layered silhouettes, the kind of sky set by what the
   mod contains, and its name set the way the game sets a title. Nothing is downloaded. */
(function () {
  'use strict';

  var KINDS = {
    scripts:  { label: 'Script mod',          sky: ['#3a1a12', '#1c0d0a', '#070504'], haze: '#8a3a22', disc: '#f0c890', glow: '#c8562a', embers: true },
    overhaul: { label: 'Scripts and assets',  sky: ['#3b2c12', '#1a130a', '#070604'], haze: '#9a7430', disc: '#f6dca0', glow: '#c99a3a', embers: true },
    assets:   { label: 'Models and files',    sky: ['#1c2c24', '#0e1612', '#050706'], haze: '#4d7a62', disc: '#dfe8cf', glow: '#5e8f72' },
    textures: { label: 'Textures',            sky: ['#1b2836', '#0d141c', '#050608'], haze: '#4e6f8f', disc: '#e6edf2', glow: '#5c83a8', stars: true },
    content:  { label: 'New content',         sky: ['#2c1f36', '#150f1b', '#060508'], haze: '#6e4f8c', disc: '#ecd9c0', glow: '#8a5fa8', stars: true },
    text:     { label: 'Text and language',   sky: ['#26272a', '#121314', '#060606'], haze: '#6a6f77', disc: '#e4e0d4', glow: '#7d838c' },
    merged:   { label: 'Merged scripts',      sky: ['#1a2328', '#0c1114', '#050607'], haze: '#48626f', disc: '#d6dee2', glow: '#587988' },
    other:    { label: 'Mod',                 sky: ['#2a2520', '#14110e', '#060505'], haze: '#6e6252', disc: '#e8dcc4', glow: '#8a7a62' }
  };
  var uid = 0;

  function hash(text) {
    var h = 2166136261 >>> 0;
    for (var i = 0; i < text.length; i++) { h ^= text.charCodeAt(i); h = Math.imul(h, 16777619) >>> 0; }
    return h >>> 0;
  }
  function rng(seed) {
    var a = seed >>> 0;
    return function () {
      a = (a + 0x6D2B79F5) >>> 0;
      var t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }
  function mix(a, b, t) {
    var pa = [1, 3, 5].map(function (i) { return parseInt(a.substr(i, 2), 16); });
    var pb = [1, 3, 5].map(function (i) { return parseInt(b.substr(i, 2), 16); });
    return '#' + pa.map(function (v, i) { return ('0' + Math.round(v + (pb[i] - v) * t).toString(16)).slice(-2); }).join('');
  }
  function f(n) { return Math.round(n * 10) / 10; }

  /* One ridge line as a closed shape. sharp > 0 gives peaks, 0 gives rolling hills. */
  function ridge(rand, w, h, base, amp, sharp, trees) {
    var waves = [];
    for (var k = 0; k < 4; k++) waves.push([0.6 + rand() * 1.2 * (k + 1), rand() * 6.283, 1 / (k + 1.4)]);
    var total = waves.reduce(function (s, v) { return s + v[2]; }, 0);
    var steps = 56, pts = [];
    for (var i = 0; i <= steps; i++) {
      var x = i / steps, y = 0;
      for (var j = 0; j < waves.length; j++) {
        var s = Math.sin(x * 6.283 * waves[j][0] + waves[j][1]);
        y += (sharp ? 1 - Math.abs(s) : (s + 1) / 2) * waves[j][2];
      }
      y = y / total;
      if (sharp) y = Math.pow(y, 1 + sharp);
      y += (rand() - 0.5) * 0.05 * (sharp ? 1.4 : 0.5);
      pts.push([x * w, base - y * amp]);
    }
    var d = 'M0 ' + h + 'L0 ' + f(pts[0][1]);
    for (var p = 1; p < pts.length; p++) d += 'L' + f(pts[p][0]) + ' ' + f(pts[p][1]);
    d += 'L' + w + ' ' + h + 'Z';
    if (trees) {
      var x0 = -rand() * 10;
      while (x0 < w + 10) {
        var idx = Math.max(0, Math.min(steps, Math.round(x0 / w * steps)));
        var gy = pts[idx][1] + 2, th = h * (0.05 + rand() * 0.075), tw = th * (0.26 + rand() * 0.1);
        d += 'M' + f(x0 - tw) + ' ' + f(gy) + 'L' + f(x0) + ' ' + f(gy - th) + 'L' + f(x0 + tw) + ' ' + f(gy) + 'Z';
        x0 += tw * (1.1 + rand() * 2.4);
      }
    }
    return d;
  }

  /* The landscape as SVG markup. */
  function scene(seedText, kind, w, h, quiet) {
    var k = KINDS[kind] || KINDS.other, rand = rng(hash(seedText)), id = 'tc' + (++uid);
    var out = '<svg viewBox="0 0 ' + w + ' ' + h + '" preserveAspectRatio="xMidYMid slice" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">';
    // the sun or moon stays off-centre, clear of the sigil and the name
    var side = rand() < 0.5 ? 0.1 + rand() * 0.2 : 0.7 + rand() * 0.2;
    var dx = w * side, dy = h * (0.13 + rand() * 0.13), dr = h * (0.06 + rand() * 0.06);
    out += '<defs><linearGradient id="' + id + 's" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="' + k.sky[1] + '"/><stop offset=".5" stop-color="' + k.sky[0] + '"/><stop offset="1" stop-color="' + k.sky[2] + '"/></linearGradient>';
    out += '<radialGradient id="' + id + 'g"><stop offset="0" stop-color="' + k.glow + '" stop-opacity=".75"/><stop offset=".35" stop-color="' + k.glow + '" stop-opacity=".22"/><stop offset="1" stop-color="' + k.glow + '" stop-opacity="0"/></radialGradient>';
    out += '<linearGradient id="' + id + 'h" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="' + k.haze + '" stop-opacity="0"/><stop offset=".55" stop-color="' + k.haze + '" stop-opacity=".34"/><stop offset="1" stop-color="' + k.haze + '" stop-opacity="0"/></linearGradient></defs>';
    out += '<rect width="' + w + '" height="' + h + '" fill="url(#' + id + 's)"/>';
    if (k.stars) {
      for (var s = 0; s < 46; s++) out += '<circle cx="' + f(rand() * w) + '" cy="' + f(rand() * h * 0.5) + '" r="' + f(0.5 + rand() * 0.9) + '" fill="#fff" opacity="' + f(0.15 + rand() * 0.5) + '"/>';
    }
    out += '<circle cx="' + f(dx) + '" cy="' + f(dy) + '" r="' + f(dr * 5.5) + '" fill="url(#' + id + 'g)"' + (quiet ? ' opacity=".5"' : '') + '/>';
    if (!quiet) out += '<circle cx="' + f(dx) + '" cy="' + f(dy) + '" r="' + f(dr) + '" fill="' + k.disc + '" opacity=".9"/>';
    var layers = 4, wooded = rand() > 0.35;
    for (var i = 0; i < layers; i++) {
      var t = i / (layers - 1);
      var base = h * (0.66 + t * 0.3 + (rand() - 0.5) * 0.04);
      var amp = h * (0.34 - t * 0.2) * (0.8 + rand() * 0.4);
      var color = mix(mix(k.haze, k.sky[0], 0.45), '#050404', 0.22 + t * 0.66);
      out += '<path d="' + ridge(rand, w, h, base, amp, i < 2 ? 0.9 - i * 0.4 : 0, wooded && i >= 2) + '" fill="' + color + '"/>';
      if (i < layers - 1) out += '<rect y="' + f(base - h * 0.16) + '" width="' + w + '" height="' + f(h * 0.3) + '" fill="url(#' + id + 'h)" opacity="' + f(0.9 - t * 0.5) + '"/>';
    }
    if (k.embers && !quiet) {
      for (var e = 0; e < 18; e++) out += '<circle cx="' + f(rand() * w) + '" cy="' + f(h * (0.3 + rand() * 0.65)) + '" r="' + f(0.6 + rand() * 1.5) + '" fill="' + k.disc + '" opacity="' + f(0.12 + rand() * 0.6) + '"/>';
    }
    return out + '</svg>';
  }

  /* The whole card: landscape, sigil, name, rule, kind. */
  function titleCard(item) {
    var kind = KINDS[item.type] ? item.type : 'other';
    var el = document.createElement('div');
    el.className = 'tc tck-' + kind;
    var name = item.name || item.folder;
    var size = name.length > 44 ? 'xs' : name.length > 28 ? 's' : name.length > 16 ? 'm' : 'l';
    el.innerHTML = scene(item.id + '|' + item.folder, kind, 640, 360, false) +
      '<div class="tc-shade"></div><div class="tc-text"><svg class="tc-sigil"><use href="#s-' + kind + '"/></svg>' +
      '<div class="tc-title tc-' + size + '"></div><div class="tc-rule"><i></i></div><div class="tc-kind"></div></div>';
    el.querySelector('.tc-title').textContent = name;
    el.querySelector('.tc-kind').textContent = KINDS[kind].label;
    return el;
  }

  window.Cards = {
    titleCard: titleCard,
    kindLabel: function (type) { return (KINDS[type] || KINDS.other).label; },
    backdrop: function (el) { el.innerHTML = scene('the path', 'other', 1600, 900, true); }
  };
})();
