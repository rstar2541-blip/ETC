'use strict';

// 엉구 메인 프로세스.
// 화면(주 모니터) 아래쪽에 투명하고 항상 위에 있는 띠 모양 창을 하나 띄우고,
// 그 안에서 엉구가 걸어 다닙니다. 창은 평소엔 클릭이 뒤로 통과하고,
// 마우스가 엉구 위에 있을 때만 클릭을 받습니다.

const { app, BrowserWindow, Menu, Tray, ipcMain, nativeImage, screen } = require('electron');
const path = require('node:path');

const STRIP_HEIGHT = 250; // 엉구가 점프하고 말풍선을 띄울 만큼의 높이
const CURSOR_POLL_MS = 33; // 마우스 위치를 읽는 주기 (약 30번/초)
const ON_TOP_REFRESH_MS = 10000; // 다른 '항상 위' 창에 밀리지 않게 주기적으로 다시 올림

let win = null;
let tray = null;
let pollTimer = null;
let onTopTimer = null;
let lastCursorKey = '';
let interactive = null;

if (!app.requestSingleInstanceLock()) {
  // 이미 켜져 있으면 새로 띄우지 않고, 켜져 있던 엉구를 보이게 합니다.
  app.quit();
} else {
  app.on('second-instance', () => showPet({ greet: true }));
  app.whenReady().then(start);
}

function start() {
  if (process.platform === 'win32') app.setAppUserModelId('com.eonggu.pet');
  if (process.platform === 'darwin' && app.dock) app.dock.hide();

  createPetWindow();
  createTray();

  const relayout = () => {
    if (win) win.setBounds(stripBounds());
  };
  screen.on('display-metrics-changed', relayout);
  screen.on('display-added', relayout);
  screen.on('display-removed', relayout);
}

function stripBounds() {
  const { workArea } = screen.getPrimaryDisplay();
  const height = Math.min(STRIP_HEIGHT, workArea.height);
  return {
    x: workArea.x,
    y: workArea.y + workArea.height - height,
    width: workArea.width,
    height,
  };
}

function createPetWindow() {
  win = new BrowserWindow({
    ...stripBounds(),
    title: '엉구',
    show: false,
    frame: false,
    transparent: true,
    backgroundColor: '#00000000',
    hasShadow: false,
    resizable: false,
    movable: false,
    minimizable: false,
    maximizable: false,
    fullscreenable: false,
    skipTaskbar: true,
    focusable: false, // 엉구를 눌러도 지금 쓰던 창의 포커스를 뺏지 않음
    alwaysOnTop: true,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      backgroundThrottling: false,
      spellcheck: false,
    },
  });

  win.setAlwaysOnTop(true, 'screen-saver');
  if (process.platform === 'darwin') {
    win.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true });
  }
  setInteractive(false);

  win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  win.webContents.on('will-navigate', (event) => event.preventDefault());

  win.loadFile(path.join(__dirname, 'renderer', 'index.html'));
  win.once('ready-to-show', () => showPet({ greet: false }));
  win.on('closed', () => {
    stopTimers();
    win = null;
  });
}

// 엉구 위에 마우스가 있을 때만 창이 클릭을 받도록 합니다.
function setInteractive(on) {
  if (!win || interactive === on) return;
  interactive = on;
  win.setIgnoreMouseEvents(!on, { forward: true });
}

function startTimers() {
  stopTimers();
  lastCursorKey = '';
  pollTimer = setInterval(sendCursor, CURSOR_POLL_MS);
  onTopTimer = setInterval(() => {
    if (win && win.isVisible()) win.setAlwaysOnTop(true, 'screen-saver');
  }, ON_TOP_REFRESH_MS);
}

function stopTimers() {
  clearInterval(pollTimer);
  clearInterval(onTopTimer);
  pollTimer = null;
  onTopTimer = null;
}

// 마우스가 엉구 창 밖(화면 위쪽)에 있어도 쳐다볼 수 있게 전역 커서 위치를 보내 줍니다.
function sendCursor() {
  if (!win || win.isDestroyed()) return;
  const p = screen.getCursorScreenPoint();
  const b = win.getBounds();
  const key = `${p.x},${p.y},${b.x},${b.y}`;
  if (key === lastCursorKey) return;
  lastCursorKey = key;
  win.webContents.send('pet:cursor', { x: p.x - b.x, y: p.y - b.y });
}

function showPet({ greet }) {
  if (!win) return;
  const wasVisible = win.isVisible();
  win.setBounds(stripBounds());
  win.showInactive();
  win.setAlwaysOnTop(true, 'screen-saver');
  startTimers();
  win.webContents.send('pet:visible', { visible: true, greet: greet && !wasVisible });
  refreshTrayMenu();
}

function hidePet() {
  if (!win) return;
  stopTimers();
  setInteractive(false);
  win.webContents.send('pet:visible', { visible: false, greet: false });
  win.hide();
  refreshTrayMenu();
}

function togglePet() {
  if (win && win.isVisible()) hidePet();
  else showPet({ greet: true });
}

// ---- 렌더러에서 오는 요청 ----

const fromPet = (event) => win && event.sender === win.webContents;

ipcMain.on('pet:interactive', (event, on) => {
  if (fromPet(event)) setInteractive(Boolean(on));
});

ipcMain.on('pet:menu', (event) => {
  if (!fromPet(event)) return;
  const say = (kind) => () => {
    if (win) win.webContents.send('pet:say', kind);
  };
  Menu.buildFromTemplate([
    { label: '응원해 줘', click: say('cheer') },
    { label: '웃긴 말 해 줘', click: say('funny') },
    { label: '안부 물어봐', click: say('checkin') },
  ]).popup({ window: win });
});

// ---- 트레이 아이콘 ----

function createTray() {
  tray = new Tray(nativeImage.createFromPath(path.join(__dirname, 'assets', 'tray.png')));
  tray.setToolTip('엉구');
  tray.on('click', togglePet);
  refreshTrayMenu();
}

function refreshTrayMenu() {
  if (!tray) return;
  const visible = Boolean(win && win.isVisible());
  const items = [
    { label: visible ? '숨기기' : '보이기', click: togglePet },
    { type: 'separator' },
  ];
  if (autoStartSupported()) {
    items.push(
      {
        label: process.platform === 'win32' ? 'Windows 시작 시 같이 켜기' : '로그인 시 같이 켜기',
        type: 'checkbox',
        checked: getAutoStart(),
        click: (item) => setAutoStart(item.checked),
      },
      { type: 'separator' },
    );
  }
  items.push({ label: '종료', click: () => app.quit() });
  tray.setContextMenu(Menu.buildFromTemplate(items));
}

// ---- 자동 실행 (설치된 앱에서만) ----

function autoStartSupported() {
  return app.isPackaged && (process.platform === 'win32' || process.platform === 'darwin');
}

function loginItemQuery() {
  // 포터블 exe는 실행할 때마다 임시 폴더에 풀리므로, 원래 exe 경로를 등록해야 합니다.
  if (process.platform !== 'win32') return {};
  return { path: process.env.PORTABLE_EXECUTABLE_FILE || process.execPath };
}

function getAutoStart() {
  return app.getLoginItemSettings(loginItemQuery()).openAtLogin;
}

function setAutoStart(on) {
  app.setLoginItemSettings({ openAtLogin: on, ...loginItemQuery() });
  refreshTrayMenu();
}

app.on('before-quit', stopTimers);
app.on('window-all-closed', () => app.quit());
