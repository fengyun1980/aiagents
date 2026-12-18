// 复合多 AI 智能体股票系统 · 手机端
// 数据来自 NAS 上的 api/server.py（只读），地址与 Token 在「设置」页填写一次即可
import React, { useCallback, useEffect, useState } from 'react';
import {
  ActivityIndicator, FlatList, RefreshControl, SafeAreaView, ScrollView,
  StyleSheet, Text, TextInput, TouchableOpacity, View,
} from 'react-native';
import { StatusBar } from 'expo-status-bar';
import { apiGet, loadSettings, saveSettings } from './api';

const C = {
  bg: '#0f1220', card: '#171a2b', line: '#242840',
  text: '#e8ecf7', muted: '#8b93ad', accent: '#667eea', up: '#ff6b6b', down: '#4cd964',
};

const TABS = [
  { key: 'overview', label: '概览', path: '/api/summary' },
  { key: 'signals', label: '卖出信号', path: '/api/signals' },
  { key: 'decisions', label: 'AI 决策', path: '/api/decisions' },
  { key: 'portfolio', label: '持仓', path: '/api/portfolio' },
  { key: 'settings', label: '设置', path: null },
];

function fmtTime(v) {
  if (!v) return '';
  return String(v).replace('T', ' ').slice(0, 16);
}

function Card({ title, children }) {
  return (
    <View style={s.card}>
      {title ? <Text style={s.cardTitle}>{title}</Text> : null}
      {children}
    </View>
  );
}

function Row({ label, value, color }) {
  return (
    <View style={s.row}>
      <Text style={s.rowLabel}>{label}</Text>
      <Text style={[s.rowValue, color ? { color } : null]} numberOfLines={2}>{value}</Text>
    </View>
  );
}

export default function App() {
  const [settings, setSettings] = useState({ baseUrl: '', token: '' });
  const [draft, setDraft] = useState({ baseUrl: '', token: '' });
  const [tab, setTab] = useState('overview');
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    (async () => {
      const saved = await loadSettings();
      setSettings(saved);
      setDraft(saved);
      if (saved.token) refresh('overview', saved);
    })();
  }, []);

  const refresh = useCallback(async (key, cfg) => {
    const target = TABS.find((t) => t.key === key);
    if (!target || !target.path) return;
    const use = cfg || settings;
    setLoading(true);
    setError('');
    try {
      const params = target.path === '/api/summary' ? {} : { limit: 30 };
      const json = await apiGet(use, target.path, params);
      setData({ key, json });
    } catch (err) {
      setData(null);
      setError(err.message || String(err));
    } finally {
      setLoading(false);
    }
  }, [settings]);

  const onTab = (key) => {
    setTab(key);
    setData(null);
    if (key !== 'settings') refresh(key);
  };

  const testConnection = async () => {
    setLoading(true);
    setError('');
    try {
      const json = await apiGet(draft, '/api/health');
      await saveSettings(draft);
      setSettings(draft);
      setData({ key: 'health', json });
    } catch (err) {
      setError(err.message || String(err));
    } finally {
      setLoading(false);
    }
  };

  const renderBody = () => {
    if (tab === 'settings') {
      return (
        <ScrollView contentContainerStyle={s.body}>
          <Card title="NAS 地址">
            <TextInput
              style={s.input}
              value={draft.baseUrl}
              onChangeText={(v) => setDraft({ ...draft, baseUrl: v })}
              placeholder="http://192.168.1.10:8504"
              placeholderTextColor={C.muted}
              autoCapitalize="none"
              autoCorrect={false}
              keyboardType="url"
            />
          </Card>
          <Card title="API Token">
            <TextInput
              style={s.input}
              value={draft.token}
              onChangeText={(v) => setDraft({ ...draft, token: v })}
              placeholder="NAS 数据目录 api_token.txt 里的字符串"
              placeholderTextColor={C.muted}
              autoCapitalize="none"
              autoCorrect={false}
              secureTextEntry
            />
            <Text style={s.hint}>
              Token 由 API 首次启动时生成，也可以在应用数据目录的 api_token.txt 中查看。
            </Text>
          </Card>
          <TouchableOpacity style={s.primary} onPress={testConnection}>
            <Text style={s.primaryText}>测试连接并保存</Text>
          </TouchableOpacity>
          {data && data.key === 'health' ? (
            <Card title="连接成功">
              <Row label="服务器时间" value={data.json.server_time} />
              <Row label="当前模型" value={data.json.config?.model || '未配置'} />
              <Row label="AI Key" value={data.json.config?.has_ai_key ? '已配置' : '未配置'} />
              <Row label="问财 Cookie" value={data.json.config?.has_iwencai_cookie ? '已配置' : '未配置'} />
            </Card>
          ) : null}
        </ScrollView>
      );
    }

    if (error) {
      return (
        <ScrollView contentContainerStyle={s.body}>
          <View style={s.errorBox}>
            <Text style={s.errorText}>{error}</Text>
            <TouchableOpacity onPress={() => onTab(tab)}>
              <Text style={s.retry}>重试</Text>
            </TouchableOpacity>
          </View>
          <Text style={s.hint}>连不上就到「设置」核对地址与 Token；端口默认 8504。</Text>
        </ScrollView>
      );
    }

    if (!data || data.key !== tab) {
      return <View style={s.center}><ActivityIndicator color={C.accent} /></View>;
    }

    if (tab === 'overview') {
      const j = data.json;
      return (
        <ScrollView contentContainerStyle={s.body}>
          <View style={s.grid}>
            <View style={s.tile}><Text style={s.tileNum}>{j.watch_stocks}</Text><Text style={s.tileLabel}>监控持仓</Text></View>
            <View style={s.tile}><Text style={s.tileNum}>{j.sell_alerts}</Text><Text style={s.tileLabel}>卖出信号</Text></View>
            <View style={s.tile}><Text style={s.tileNum}>{j.portfolio}</Text><Text style={s.tileLabel}>持仓股票</Text></View>
            <View style={s.tile}><Text style={s.tileNum}>{j.smart_tasks}</Text><Text style={s.tileLabel}>盯盘任务</Text></View>
            <View style={s.tile}><Text style={s.tileNum}>{j.ai_decisions}</Text><Text style={s.tileLabel}>AI 决策</Text></View>
            <View style={s.tile}><Text style={s.tileNum}>{j.longhubang_records}</Text><Text style={s.tileLabel}>龙虎榜记录</Text></View>
          </View>
          <Text style={s.hint}>选股、批量分析等重任务仍在网页端执行，本页只做手机查看。</Text>
        </ScrollView>
      );
    }

    if (tab === 'signals') {
      return (
        <FlatList
          data={data.json.items || []}
          keyExtractor={(_, i) => String(i)}
          contentContainerStyle={s.body}
          renderItem={({ item }) => (
            <Card title={`${item.stock_name || '未知'} ${item.stock_code}`}>
              <Row label="类型" value={item.alert_type === 'ma_cross' ? '均线信号' : item.alert_type} color={C.up} />
              <Row label="现价" value={String(item.current_price ?? '-')} />
              <Row label="持有天数" value={String(item.holding_days ?? '-')} />
              <Row label="时间" value={fmtTime(item.alert_time)} />
              <Text style={s.reason}>{item.alert_reason}</Text>
            </Card>
          )}
          ListEmptyComponent={<Text style={s.hint}>暂无卖出信号</Text>}
        />
      );
    }

    if (tab === 'decisions') {
      return (
        <FlatList
          data={data.json.items || []}
          keyExtractor={(_, i) => String(i)}
          contentContainerStyle={s.body}
          renderItem={({ item }) => {
            const color = item.action === 'BUY' ? C.up : item.action === 'SELL' ? C.down : C.muted;
            return (
              <Card title={`${item.stock_name || ''} ${item.stock_code}`}>
                <Row label="动作" value={`${item.action}（置信度 ${item.confidence ?? '-'}）`} color={color} />
                <Row label="时段" value={item.trading_session || '-'} />
                <Row label="时间" value={fmtTime(item.decision_time)} />
                <Text style={s.reason} numberOfLines={4}>{item.reasoning}</Text>
              </Card>
            );
          }}
          ListEmptyComponent={<Text style={s.hint}>暂无 AI 决策记录</Text>}
        />
      );
    }

    if (tab === 'portfolio') {
      return (
        <FlatList
          data={data.json.items || []}
          keyExtractor={(_, i) => String(i)}
          contentContainerStyle={s.body}
          renderItem={({ item }) => {
            const a = item.latest_analysis || {};
            return (
              <Card title={`${item.name || ''} ${item.code}`}>
                <Row label="成本" value={String(item.cost_price ?? '-')} />
                <Row label="数量" value={String(item.quantity ?? '-')} />
                <Row label="最新评级" value={a.rating || '无分析记录'} color={C.accent} />
                <Row label="现价 / 目标" value={`${a.current_price ?? '-'} / ${a.target_price ?? '-'}`} />
                <Row label="分析时间" value={fmtTime(a.analysis_time)} />
              </Card>
            );
          }}
          ListEmptyComponent={<Text style={s.hint}>暂无持仓</Text>}
        />
      );
    }
    return null;
  };

  return (
    <SafeAreaView style={s.safe}>
      <StatusBar style="light" />
      <View style={s.header}>
        <Text style={s.title}>AI 股票助手</Text>
        <TouchableOpacity onPress={() => onTab(tab)} style={s.refreshBtn}>
          <Text style={s.refreshText}>{loading ? '刷新中' : '刷新'}</Text>
        </TouchableOpacity>
      </View>
      <View style={s.tabs}>
        {TABS.map((t) => (
          <TouchableOpacity key={t.key} onPress={() => onTab(t.key)} style={[s.tab, tab === t.key && s.tabActive]}>
            <Text style={[s.tabText, tab === t.key && s.tabTextActive]}>{t.label}</Text>
          </TouchableOpacity>
        ))}
      </View>
      <View style={s.flex}>{renderBody()}</View>
    </SafeAreaView>
  );
}

const s = StyleSheet.create({
  safe: { flex: 1, backgroundColor: C.bg },
  flex: { flex: 1 },
  header: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', paddingHorizontal: 16, paddingTop: 12, paddingBottom: 8 },
  title: { color: C.text, fontSize: 20, fontWeight: '700' },
  refreshBtn: { paddingHorizontal: 12, paddingVertical: 6, borderRadius: 8, backgroundColor: C.card },
  refreshText: { color: C.accent, fontSize: 13 },
  tabs: { flexDirection: 'row', paddingHorizontal: 8, paddingBottom: 8 },
  tab: { flex: 1, alignItems: 'center', paddingVertical: 8, marginHorizontal: 2, borderRadius: 8 },
  tabActive: { backgroundColor: C.accent },
  tabText: { color: C.muted, fontSize: 12 },
  tabTextActive: { color: '#fff', fontWeight: '600' },
  body: { padding: 12, paddingBottom: 40, gap: 10 },
  card: { backgroundColor: C.card, borderRadius: 12, padding: 12, marginBottom: 10 },
  cardTitle: { color: C.text, fontSize: 15, fontWeight: '600', marginBottom: 8 },
  row: { flexDirection: 'row', justifyContent: 'space-between', paddingVertical: 3 },
  rowLabel: { color: C.muted, fontSize: 13 },
  rowValue: { color: C.text, fontSize: 13, maxWidth: '62%', textAlign: 'right' },
  reason: { color: C.muted, fontSize: 12, marginTop: 8, lineHeight: 18 },
  grid: { flexDirection: 'row', flexWrap: 'wrap', gap: 10 },
  tile: { width: '31%', backgroundColor: C.card, borderRadius: 12, paddingVertical: 16, alignItems: 'center' },
  tileNum: { color: C.text, fontSize: 22, fontWeight: '700' },
  tileLabel: { color: C.muted, fontSize: 11, marginTop: 4 },
  input: { backgroundColor: '#0c0f1c', borderRadius: 8, paddingHorizontal: 12, paddingVertical: 10, color: C.text, fontSize: 14 },
  hint: { color: C.muted, fontSize: 12, lineHeight: 18, marginTop: 10 },
  primary: { backgroundColor: C.accent, borderRadius: 10, paddingVertical: 14, alignItems: 'center', marginBottom: 10 },
  primaryText: { color: '#fff', fontWeight: '600' },
  errorBox: { backgroundColor: '#2a1620', borderRadius: 10, padding: 14, borderLeftWidth: 4, borderLeftColor: C.up },
  errorText: { color: '#ffb3b3', fontSize: 13, lineHeight: 19 },
  retry: { color: C.accent, marginTop: 10, fontSize: 13 },
  center: { flex: 1, alignItems: 'center', justifyContent: 'center' },
});
