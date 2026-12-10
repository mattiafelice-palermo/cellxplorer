import { fastPlotImages } from "./fastPlotImages";
import {
  HOVER_SIZE,
  HOVER_THUMBNAIL,
  hoverFigure,
  portableSvg,
  rasterThumbnail,
  type PortableFigure,
} from "./plotImages";

/**
 * The 4:3 hover thumbnail of the Analysis Database and Projects panel.
 *
 * A wide plot scaled into a 4:3 bitmap remains a wide plot with whitespace, so
 * Plotly lays the figure out again at 4:3 first. Drawn fast when that is exact
 * (Spec 132.3 P4), else by Plotly's export. Spec 132.6 D2: made on first
 * hover from the stored figure, no longer upfront with every saved plot.
 */
export async function hoverPreviewThumbnail(figure: PortableFigure): Promise<string> {
  const fast = await fastPlotImages(hoverFigure(figure), HOVER_SIZE, HOVER_THUMBNAIL, false).catch(
    () => null,
  );
  if (fast) return fast.thumbnail;
  const svg = await portableSvg(figure, { ...HOVER_SIZE, hideLegend: true });
  return rasterThumbnail(svg, HOVER_THUMBNAIL.width, HOVER_THUMBNAIL.height, HOVER_THUMBNAIL.fontFloor);
}
