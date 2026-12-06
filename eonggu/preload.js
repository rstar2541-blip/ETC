'use strict';

// 렌더러(엉구 그림)가 메인 프로세스와 주고받을 수 있는 것만 열어 둡니다.
const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('eonggu', {
  setInteractive: (on) => ipcRenderer.send('pet:interactive', Boolean(on)),
  showMenu: () => ipcRenderer.send('pet:menu'),
  onCursor: (callback) => ipcRenderer.on('pet:cursor', (_event, point) => callback(point)),
  onSay: (callback) => ipcRenderer.on('pet:say', (_event, kind) => callback(kind)),
  onVisible: (callback) => ipcRenderer.on('pet:visible', (_event, state) => callback(state)),
});
