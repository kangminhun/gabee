import { Ionicons } from "@expo/vector-icons";
import { useFocusEffect, useRouter } from "expo-router";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Pressable, ScrollView, StyleSheet, Text, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import { colors, font, radius, spacing } from "@/theme";

import { ME_ID } from "../../mock";
import { useMembers } from "../../store";
import { ensureSeeded, listEntries, listFamilyToday, listItems, loadTabOrder, replaceItems, setEntry } from "../api";
import DailyRow from "../components/DailyRow";
import SortableList from "../components/SortableList";
import {
  ROW_GAP,
  ROW_HEIGHT,
  applyCheck,
  applyStep,
  familyRowsOf,
  formatClock,
  formatDayLabel,
  lastRecordOf,
  nowClock,
  normalizeTabs,
  progressOf,
  reorderVisibleItems,
  tabLabel,
  todayItemsOf,
  visibleTabIds,
} from "../logic";
import { useDailyScope } from "../scope";
import { todayKey } from "../../utils/date";

/**
 * 데일리 체크 메인: 내 탭(체크·횟수·손잡이로 순서 바꾸기)과 가족 탭(보기만). 탭 줄 오른쪽 "편집"은 탭 순서 화면, 오른쪽 위 "편집"은 내 항목 편집 화면으로 간다.
 * 저장은 이 폰에만 하고(api.js), 가족 기록은 mock 이다. 처음 열 때 한 번만 시안의 가상 데이터를 채운다. 화면에 올 때마다 다시 읽는다.
 */
export default function DailyCheckScreen() {
  const router = useRouter();
  const scope = useDailyScope();
  const members = useMembers();
  const today = todayKey();

  const [items, setItems] = useState([]);
  const [entries, setEntries] = useState({});
  const [tabState, setTabState] = useState({ order: [], hidden: [] });
  const [familyItems, setFamilyItems] = useState({});
  const [tab, setTab] = useState(ME_ID);
  const [dragging, setDragging] = useState(false); // 줄을 끄는 중이면 바깥 스크롤을 잠근다

  // 가족 구성원(나 제외). 키 글자로 묶어 두면 목록이 같을 때 다시 읽지 않는다.
  const familyIds = useMemo(() => members.filter((m) => m.id !== ME_ID).map((m) => m.id), [members]);
  const familyKey = familyIds.join(",");
  const tabs = normalizeTabs(tabState, familyIds);
  const visibleIds = visibleTabIds(tabs);
  const nameOf = (id) => members.find((m) => m.id === id)?.name ?? "";

  useFocusEffect(
    useCallback(() => {
      let alive = true;
      ensureSeeded(scope, today)
        .then(() => Promise.all([listItems(scope), listEntries(scope, today), loadTabOrder(scope)]))
        .then(([its, ens, tb]) => {
          if (!alive) return;
          setItems(its);
          setEntries(ens);
          setTabState(tb);
        });
      return () => {
        alive = false;
      };
    }, [scope, today]),
  );

  // 가족 구성원마다 오늘 항목을 한 번 읽는다(탭 라벨의 완료 수에 쓴다).
  useEffect(() => {
    let alive = true;
    const ids = familyKey ? familyKey.split(",") : [];
    Promise.all(ids.map(async (id) => [id, await listFamilyToday(id)])).then((pairs) => {
      if (alive) setFamilyItems(Object.fromEntries(pairs));
    });
    return () => {
      alive = false;
    };
  }, [familyKey]);

  // 탭 줄: 나(고정) + 보이는 가족. 라벨은 "이름 완료/전체".
  const mine = todayItemsOf(items, today);
  const myIds = mine.map((item) => item.id);
  const myProgress = progressOf(mine, (item) => entries[item.id]);
  const familyRows = (id) => familyRowsOf(familyItems[id] ?? [], today);
  const tabList = [
    { id: ME_ID, label: tabLabel("나", myProgress.done, myProgress.total) },
    ...visibleIds.map((id) => {
      const p = progressOf(familyRows(id), (row) => row.entry);
      return { id, label: tabLabel(nameOf(id), p.done, p.total) };
    }),
  ];
  const activeTab = tabList.some((t) => t.id === tab) ? tab : ME_ID;
  const isMe = activeTab === ME_ID;
  const activeRows = isMe ? [] : familyRows(activeTab);
  const activeProgress = progressOf(activeRows, (row) => row.entry);

  const leave = () => (router.canGoBack() ? router.back() : router.replace("/(tabs)/schedule"));
  const pickTab = (id) => setTab(id);

  // 한 번 체크·횟수는 바로 화면에 반영하고 이 폰에 저장한다.
  const persistEntry = (itemId, next) => {
    setEntries((prev) => ({ ...prev, [itemId]: next }));
    setEntry(scope, today, itemId, next);
  };
  const onCheck = (item) => persistEntry(item.id, applyCheck(entries[item.id], nowClock()));
  const onStep = (item, delta) => persistEntry(item.id, applyStep(item, entries[item.id], delta, nowClock()));

  // 끌어서 놓으면: 오늘 보이는 항목끼리 자리를 바꾸고 전체 목록을 저장한다.
  const onReorder = (from, to) => {
    const next = reorderVisibleItems(items, myIds, from, to);
    setItems(next);
    replaceItems(scope, next);
  };

  return (
    <SafeAreaView style={styles.safe} edges={["top"]}>
      <ScrollView
        contentContainerStyle={styles.content}
        showsVerticalScrollIndicator={false}
        scrollEnabled={!dragging}
      >
        <View style={styles.head}>
          <View style={styles.headText}>
            <Pressable
              onPress={leave}
              style={styles.back}
              accessibilityRole="button"
              accessibilityLabel="일정으로 돌아가기"
              hitSlop={6}
            >
              <Ionicons name="chevron-back" size={20} color={colors.accent} />
              <Text style={styles.backText}>일정</Text>
            </Pressable>
            <Text style={styles.title} accessibilityRole="header">
              하루의 온도
            </Text>
            <Text style={styles.date}>{formatDayLabel(today)}</Text>
          </View>
          <Pressable
            onPress={() => router.push("/schedule/daily-edit")}
            style={styles.editLink}
            accessibilityRole="button"
            accessibilityLabel="내 항목 편집"
          >
            <Text style={styles.editText}>편집</Text>
          </Pressable>
        </View>

        <View style={styles.tabBar}>
          <ScrollView horizontal showsHorizontalScrollIndicator={false} style={styles.tabScroll} contentContainerStyle={styles.tabRow}>
            {tabList.map((t) => {
              const on = t.id === activeTab;
              return (
                <Pressable
                  key={t.id}
                  onPress={() => pickTab(t.id)}
                  style={[styles.tab, on ? styles.tabOn : styles.tabOff]}
                  accessibilityRole="button"
                  accessibilityState={{ selected: on }}
                  accessibilityLabel={`${t.label} 탭`}
                >
                  <Text style={[styles.tabText, on ? styles.tabTextOn : styles.tabTextOff]}>{t.label}</Text>
                </Pressable>
              );
            })}
          </ScrollView>
          <Pressable
            onPress={() => router.push("/schedule/daily-tabs")}
            style={styles.tabEdit}
            accessibilityRole="button"
            accessibilityLabel="탭 순서 편집"
          >
            <Ionicons name="swap-vertical-outline" size={18} color={colors.text} />
            <Text style={styles.tabEditText}>편집</Text>
          </Pressable>
        </View>

        {isMe ? (
          <ProgressCard tone="me" title="오늘 나의 체크" done={myProgress.done} total={myProgress.total} pct={myProgress.pct} />
        ) : (
          <ProgressCard
            tone="family"
            title={`${nameOf(activeTab)}의 오늘`}
            done={activeProgress.done}
            total={activeProgress.total}
            pct={activeProgress.pct}
            last={lastRecordOf(activeRows)}
          />
        )}

        <View style={styles.list}>
          {isMe ? (
            mine.length ? (
              <SortableList
                data={mine}
                rowHeight={ROW_HEIGHT}
                gap={ROW_GAP}
                onReorder={onReorder}
                onDragActive={setDragging}
                handleLabel={(item) => item.name}
                renderRow={(item, _index, handle) => (
                  <DailyRow
                    item={item}
                    entry={entries[item.id]}
                    handle={handle}
                    onCheck={() => onCheck(item)}
                    onStep={(delta) => onStep(item, delta)}
                  />
                )}
              />
            ) : (
              <Text style={styles.empty}>오늘 해당하는 항목이 없어요. 아래에서 추가해 보세요.</Text>
            )
          ) : activeRows.length ? (
            activeRows.map((row) => (
              <View key={row.id} style={styles.familyRow}>
                <DailyRow item={row} entry={row.entry} family />
              </View>
            ))
          ) : (
            <Text style={styles.empty}>가족에게 보이는 항목이 오늘 없어요.</Text>
          )}
        </View>

        {isMe ? (
          <View style={styles.footer}>
            <Text style={styles.hint}>왼쪽 손잡이를 잡고 끌면 순서가 바뀌어요</Text>
            <Pressable
              onPress={() => router.push("/schedule/daily-item")}
              style={styles.addButton}
              accessibilityRole="button"
              accessibilityLabel="매일 챙길 일 추가"
            >
              <Text style={styles.addText}>+ 매일 챙길 일 추가</Text>
            </Pressable>
          </View>
        ) : (
          <Text style={styles.notice}>기록 없음은 안 했다는 뜻이 아니에요</Text>
        )}
      </ScrollView>
    </SafeAreaView>
  );
}

/** 진행률 카드. 내 탭은 복숭아색 옅은 바탕, 가족 탭은 녹색 옅은 바탕이다. */
function ProgressCard({ tone, title, done, total, pct, last = null }) {
  const family = tone === "family";
  return (
    <View style={[styles.progress, family ? styles.progressFamily : styles.progressMe]}>
      <View style={styles.progressTop}>
        <Text style={[styles.progressTitle, family && styles.progressTitleFamily]}>{title}</Text>
        <Text style={[styles.progressCount, family && styles.progressTitleFamily]}>{`${done} / ${total} 완료`}</Text>
      </View>
      <View style={styles.bar}>
        <View style={[styles.barFill, { width: `${pct}%` }]} />
      </View>
      {family && last ? <Text style={styles.lastText}>{`마지막 기록 ${formatClock(last)}`}</Text> : null}
    </View>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: colors.background },
  content: { paddingBottom: spacing.xxl, paddingTop: spacing.xl, gap: spacing.md },
  head: { flexDirection: "row", justifyContent: "space-between", alignItems: "flex-start", paddingHorizontal: spacing.xl, gap: spacing.md },
  headText: { flex: 1, gap: 2 },
  back: { flexDirection: "row", alignItems: "center", minHeight: 44, marginLeft: -8, paddingHorizontal: 8, gap: 2, alignSelf: "flex-start" },
  backText: { fontSize: 14, fontWeight: "500", color: colors.accent },
  title: { ...font.page, color: colors.text },
  date: { ...font.body, fontSize: 14, lineHeight: 20, color: colors.textSub },
  editLink: { minHeight: 44, justifyContent: "center", paddingHorizontal: 4 },
  editText: { fontSize: 15, fontWeight: "500", color: colors.text },
  tabBar: { flexDirection: "row", alignItems: "center", gap: 8, paddingHorizontal: spacing.xl },
  tabScroll: { flex: 1, minWidth: 0 },
  tabRow: { gap: 6, alignItems: "center" },
  tab: { height: 44, paddingHorizontal: 13, borderRadius: 22, justifyContent: "center" },
  tabOn: { backgroundColor: colors.text },
  tabOff: { borderWidth: 1, borderColor: colors.border, backgroundColor: colors.card },
  tabText: { fontSize: 15 },
  tabTextOn: { fontWeight: "700", color: colors.background },
  tabTextOff: { fontWeight: "500", color: colors.text },
  tabEdit: {
    flexShrink: 0,
    height: 44,
    paddingHorizontal: 12,
    borderRadius: 22,
    borderWidth: 1,
    borderColor: colors.placeholder,
    backgroundColor: colors.background,
    flexDirection: "row",
    alignItems: "center",
    gap: 4,
  },
  tabEditText: { fontSize: 14, fontWeight: "500", color: colors.text },
  progress: { marginHorizontal: spacing.xl, paddingVertical: 16, paddingHorizontal: 18, borderRadius: radius.lg, gap: 10 },
  progressMe: { backgroundColor: colors.surfaceStrong },
  progressFamily: { backgroundColor: colors.successSoft },
  progressTop: { flexDirection: "row", justifyContent: "space-between", alignItems: "baseline" },
  progressTitle: { fontSize: 16, fontWeight: "700", color: colors.text },
  progressCount: { fontSize: 15, fontWeight: "500", color: colors.text },
  progressTitleFamily: { color: colors.success },
  bar: { height: 8, borderRadius: 4, backgroundColor: colors.background, overflow: "hidden" },
  barFill: { height: 8, borderRadius: 4, backgroundColor: colors.success },
  lastText: { fontSize: 13, color: colors.success },
  list: { paddingHorizontal: spacing.xl },
  familyRow: { marginBottom: ROW_GAP },
  empty: { ...font.caption, color: colors.textSub, textAlign: "center", paddingVertical: spacing.lg },
  footer: { paddingHorizontal: spacing.xl, gap: 8, paddingTop: 4 },
  hint: { ...font.caption, color: colors.textSub, textAlign: "center" },
  addButton: {
    height: 56,
    borderRadius: radius.button,
    borderWidth: 1.5,
    borderStyle: "dashed",
    borderColor: colors.placeholder,
    alignItems: "center",
    justifyContent: "center",
  },
  addText: { fontSize: 16, fontWeight: "500", color: colors.textSub },
  notice: { ...font.caption, color: colors.textSub, textAlign: "center", paddingHorizontal: spacing.xl },
});
