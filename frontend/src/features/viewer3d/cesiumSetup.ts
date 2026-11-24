// Must be imported before any Cesium code runs: points Cesium at the static Workers/Assets
// copied by vite-plugin-static-copy (see vite.config.ts). No Cesium ion token is used.
declare global {
  interface Window {
    CESIUM_BASE_URL?: string;
  }
}

window.CESIUM_BASE_URL = '/cesium/';

export {};
