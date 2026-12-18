// 与 NAS 上 api/server.py 通信的极简客户端：地址与 Token 存在手机本地
import AsyncStorage from '@react-native-async-storage/async-storage';

const SETTINGS_KEY = 'agentsstock.settings';

export const defaultSettings = { baseUrl: 'http://192.168.1.10:8504', token: '' };

export async function loadSettings() {
  try {
    const raw = await AsyncStorage.getItem(SETTINGS_KEY);
    if (!raw) return { ...defaultSettings };
    return { ...defaultSettings, ...JSON.parse(raw) };
  } catch (e) {
    return { ...defaultSettings };
  }
}

export async function saveSettings(settings) {
  await AsyncStorage.setItem(SETTINGS_KEY, JSON.stringify(settings));
}

function normalizeBase(url) {
  let u = (url || '').trim();
  if (!u) throw new Error('请先在「设置」里填写 NAS 地址');
  if (!/^https?:\/\//i.test(u)) u = `http://${u}`;
  return u.replace(/\/+$/, '');
}

export async function apiGet(settings, path, params = {}) {
  const base = normalizeBase(settings.baseUrl);
  const query = Object.entries(params)
    .filter(([, v]) => v !== undefined && v !== null && v !== '')
    .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(v)}`)
    .join('&');
  const url = `${base}${path}${query ? `?${query}` : ''}`;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 12000);
  try {
    const resp = await fetch(url, {
      headers: settings.token ? { Authorization: `Bearer ${settings.token}` } : {},
      signal: controller.signal,
    });
    const text = await resp.text();
    let data;
    try {
      data = text ? JSON.parse(text) : {};
    } catch (e) {
      throw new Error(`返回的不是 JSON（HTTP ${resp.status}）`);
    }
    if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);
    return data;
  } catch (err) {
    if (err.name === 'AbortError') throw new Error('连接超时：检查地址、端口与手机是否同一局域网');
    throw err;
  } finally {
    clearTimeout(timer);
  }
}
