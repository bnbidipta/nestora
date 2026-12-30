/**
 * Nestora's two fonts, everywhere (pages, share video, 3D labels, plans):
 *  - Libre Caslon Display, regular only: page and section titles.
 *  - Schibsted Grotesk 400/500/600: everything else (labels, buttons, prices, measurements).
 * Self-hosted (app/fonts, OFL 1.1) so the build never fetches Google Fonts.
 */
import localFont from 'next/font/local';

export const display = localFont({ src: '../app/fonts/LibreCaslonDisplay-Regular-latin.woff2', weight: '400', variable: '--font-display', display: 'swap', fallback: ['Georgia', 'serif'] });
export const body = localFont({ src: '../app/fonts/SchibstedGrotesk-latin.woff2', weight: '400 600', variable: '--font-body', display: 'swap', fallback: ['Helvetica Neue', 'Arial', 'sans-serif'] });

/** CSS font-family lists for canvas text (canvas can't read CSS variables). */
export const CANVAS_BODY = `${body.style.fontFamily}, sans-serif`;
export const CANVAS_DISPLAY = `${display.style.fontFamily}, serif`;
