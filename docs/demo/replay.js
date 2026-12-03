// Replays the drawing commands Pushpin records (user_interface/recording_context.py)
// on a canvas: the browser's stand-in for display_process.py's Cairo worker.

export const WIDTH = 960;
export const HEIGHT = 160;

/** The CSS font for a Cairo toy font face. Must match cssFont in py/shims/cairo.py,
 *  which measures text for the layout this draws. */
export function cssFont(family, slant, weight, size) {
  return `${slant ? "italic " : ""}${weight ? "bold " : ""}${size}px ${family}, sans-serif`;
}

const rgb = (r, g, b, a = 1) =>
  `rgba(${Math.round(r * 255)}, ${Math.round(g * 255)}, ${Math.round(b * 255)}, ${a})`;

export function replay(ctx, commands) {
  // A fresh Cairo surface: black, black source, 2 px lines, 10 px sans
  ctx.save();
  ctx.fillStyle = "#000";
  ctx.fillRect(0, 0, WIDTH, HEIGHT);
  ctx.fillStyle = ctx.strokeStyle = "#000";
  ctx.lineWidth = 2;
  ctx.textBaseline = "alphabetic";
  let face = ["sans-serif", 0, 0];
  let size = 10;
  const faces = [];
  ctx.font = cssFont(...face, size);
  let x = 0, y = 0; // Cairo's current point (show_text draws there and moves it on)
  ctx.beginPath();

  for (const [op, ...a] of commands) {
    switch (op) {
      case "save": ctx.save(); faces.push([face, size, x, y]); break;
      case "restore": ctx.restore(); if (faces.length) [face, size] = faces.pop(); break;
      case "set_source_rgb": ctx.fillStyle = ctx.strokeStyle = rgb(a[0], a[1], a[2]); break;
      case "set_source_rgba": ctx.fillStyle = ctx.strokeStyle = rgb(a[0], a[1], a[2], a[3]); break;
      case "select_font_face": face = [a[0], a[1], a[2]]; ctx.font = cssFont(...face, size); break;
      case "set_font_size": size = a[0]; ctx.font = cssFont(...face, size); break;
      case "show_text": {
        const text = String(a[0]);
        ctx.fillText(text, x, y);
        x += ctx.measureText(text).width;
        break;
      }
      case "move_to": [x, y] = a; ctx.moveTo(x, y); break;
      case "line_to": [x, y] = a; ctx.lineTo(x, y); break;
      case "arc": {
        const [xc, yc, r, a1, a2] = a;
        ctx.arc(xc, yc, r, a1, a2);
        x = xc + r * Math.cos(a2); y = yc + r * Math.sin(a2);
        break;
      }
      case "rectangle": ctx.rect(...a); [x, y] = a; break;
      case "close_path": ctx.closePath(); break;
      case "fill": ctx.fill(); ctx.beginPath(); break;
      case "fill_preserve": ctx.fill(); break;
      case "stroke": ctx.stroke(); ctx.beginPath(); break;
      case "paint": ctx.fillRect(0, 0, WIDTH, HEIGHT); break;
      case "set_line_width": ctx.lineWidth = a[0]; break;
      default: break;
    }
  }
  ctx.restore();
}
