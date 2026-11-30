declare module "tinycolor2" {
  interface TinyColor {
    isValid(): boolean;
    toHsl(): { h: number; s: number; l: number; a: number };
    toHexString(): string;
    toRgbString(): string;
  }
  const tinycolor: {
    (color: string | { h: number; s: number; l: number; a?: number }): TinyColor;
    mix(first: string, second: string, amount: number): TinyColor;
  };
  export default tinycolor;
}
