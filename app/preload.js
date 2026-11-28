// The only bridge between the window and the desktop: where the engine is, the
// folder picker, and opening a folder in Explorer.
const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('host', {
  config: () => ipcRenderer.invoke('config'),
  pickFolder: () => ipcRenderer.invoke('pick-folder'),
  openFolder: (target) => ipcRenderer.invoke('open-folder', target),
});
