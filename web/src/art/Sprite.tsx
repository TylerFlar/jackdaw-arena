import type { CSSProperties } from "react";
import { ART_ROOT, type Art } from "./art";
import type { Cell } from "./cells";

/** One atlas cell, filling the element: CSS sets the size, so any size scales the sprite. */
export function Sprite({ art, cell, className }: { art: Art; cell: Cell; className?: string }) {
  return <span aria-hidden="true" className={className ? `sprite ${className}` : "sprite"} style={spriteStyle(art, cell)} />;
}

export function spriteStyle(art: Art, cell: Cell): CSSProperties {
  const a = art.atlases[cell.atlas];
  const cols = a.size[0] / a.cell[0];
  const rows = a.size[1] / a.cell[1];
  const at = (i: number, n: number) => (n > 1 ? (i / (n - 1)) * 100 : 0);
  return {
    backgroundImage: `url(${ART_ROOT}${a.file})`,
    backgroundSize: `${cols * 100}% ${rows * 100}%`,
    backgroundPosition: `${at(cell.x, cols)}% ${at(cell.y, rows)}%`,
  };
}

/** The cell as a mask: an effect drawn through it shows only where the sprite does, so an
 * edition's sheen or a debuff's cross keeps to the card's own shape. */
export function maskStyle(art: Art, cell: Cell): CSSProperties {
  const s = spriteStyle(art, cell);
  const image = String(s.backgroundImage);
  const size = String(s.backgroundSize);
  const position = String(s.backgroundPosition);
  return {
    maskImage: image,
    maskSize: size,
    maskPosition: position,
    maskRepeat: "no-repeat",
    WebkitMaskImage: image,
    WebkitMaskSize: size,
    WebkitMaskPosition: position,
    WebkitMaskRepeat: "no-repeat",
  };
}

/** The negative edition as a colour matrix, fitted to the game's shader (negative.fs): the
 * lightness turned over, the hues mirrored (red reads yellow, blue cyan) and a dark teal laid
 * in, so white goes slate and black goes white. */
const NEGATIVE =
  "-0.097 0.096 -0.797 0 1.105 0.087 -0.725 -0.089 0 1.113 -0.710 -0.087 0.085 0 1.114 0 0 0 1 0";

/** SVG filters the cards' CSS refers to (`filter: url(#jd-negative)`): render once on a page
 * that draws cards. */
export function ArtFilters() {
  return (
    <svg className="art-filters" aria-hidden="true" focusable="false" width="0" height="0">
      <filter id="jd-negative" colorInterpolationFilters="sRGB">
        <feColorMatrix type="matrix" values={NEGATIVE} />
      </filter>
    </svg>
  );
}
