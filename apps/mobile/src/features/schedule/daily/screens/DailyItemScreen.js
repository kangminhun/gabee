import { useLocalSearchParams, useRouter } from "expo-router";
import { useEffect, useState } from "react";
import { Alert, KeyboardAvoidingView, Platform, Pressable, ScrollView, StyleSheet, Switch, Text, TextInput, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import IconButton from "@/shared/components/IconButton";
import { colors, font, radius, spacing } from "@/theme";

import { FormField, TextBox } from "../../components/FormControls";
import SegmentedControl from "../../components/SegmentedControl";
import { deleteItem, listItems, saveItem } from "../api";
import {
  ALL_DAYS,
  DAY_PRESETS,
  WEEK_DAYS,
  buildItem,
  formatGoal,
  matchDayPreset,
  parseGoal,
  presetDays,
  stepGoalText,
  validateItem,
} from "../logic";
import { useDailyScope } from "../scope";

const TYPE_OPTIONS = [
  { key: "check", label: "한 번 체크" },
  { key: "count", label: "횟수 세기" },
];

/**
 * 항목 추가·수정. 헤더·버튼 배치는 일정 등록 화면(RegisterScreen)과 같다.
 * params.id 가 있으면 그 항목을 불러와 고친다. 체크 방식, 하루 목표(횟수일 때), 반복 요일(빠른 선택 포함),
 * 알림(아직 준비 중이라 끈 채로 비활성), 가족에게 보이기를 정한다.
 */
export default function DailyItemScreen() {
  const router = useRouter();
  const params = useLocalSearchParams();
  const editingId = typeof params.id === "string" ? params.id : "";
  const scope = useDailyScope();

  const [name, setName] = useState("");
  const [type, setType] = useState("check");
  const [goalText, setGoalText] = useState("8");
  const [days, setDays] = useState(ALL_DAYS);
  const [alarm] = useState(false); // 알림은 아직 준비 중이라 바꿀 수 없다
  const [share, setShare] = useState(true);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  // 수정이면 저장된 항목을 채워 넣는다.
  useEffect(() => {
    if (!editingId) return;
    let alive = true;
    listItems(scope).then((list) => {
      const item = list.find((x) => x.id === editingId);
      if (!alive || !item) return;
      setName(item.name);
      setType(item.type);
      setGoalText(formatGoal(item.goal, item.unit));
      setDays(item.days);
      setShare(Boolean(item.shareWithFamily));
    });
    return () => {
      alive = false;
    };
  }, [editingId, scope]);

  const leave = () => (router.canGoBack() ? router.back() : router.replace("/schedule/daily-check"));
  const toggleDay = (key) => setDays((prev) => (prev.includes(key) ? prev.filter((x) => x !== key) : [...prev, key]));
  const pickPreset = (key) => setDays(presetDays(key));
  const activePreset = matchDayPreset(days);

  const save = async () => {
    if (busy) return;
    const draft = { id: editingId || undefined, name, type, goalText, days, alarm, shareWithFamily: share };
    const check = validateItem(draft);
    if (!check.ok) {
      setError(check.error);
      return;
    }
    setBusy(true);
    await saveItem(scope, buildItem(draft));
    leave();
  };

  const remove = () => {
    Alert.alert("이 항목을 지울까요?", name, [
      { text: "취소", style: "cancel" },
      {
        text: "지우기",
        style: "destructive",
        onPress: async () => {
          await deleteItem(scope, editingId);
          leave();
        },
      },
    ]);
  };

  const goal = parseGoal(goalText);
  const isCountType = type === "count";
  const editing = Boolean(editingId);

  return (
    <SafeAreaView style={styles.safe} edges={["top"]}>
      <KeyboardAvoidingView style={styles.safe} behavior="padding">
        <ScrollView
          contentContainerStyle={styles.content}
          keyboardShouldPersistTaps="handled"
          keyboardDismissMode={Platform.OS === "ios" ? "interactive" : "on-drag"}
          showsVerticalScrollIndicator={false}
        >
          <View style={styles.body}>
            <View style={styles.top}>
              <View style={styles.titleBox}>
                <IconButton name="chevron-back" label="뒤로" onPress={leave} />
                <Text style={styles.title} accessibilityRole="header">
                  {editing ? "수정" : "추가"}
                </Text>
              </View>
              <View style={styles.topActions}>
                <Pressable onPress={save} hitSlop={10} accessibilityRole="button" accessibilityLabel={editing ? "저장" : "등록"}>
                  <Text style={styles.cancel}>{editing ? "저장" : "등록"}</Text>
                </Pressable>
                <Pressable onPress={leave} hitSlop={10} accessibilityRole="button" accessibilityLabel="취소">
                  <Text style={styles.cancel}>취소</Text>
                </Pressable>
              </View>
            </View>

            <FormField label="이름">
              <TextBox
                value={name}
                onChangeText={(text) => {
                  setName(text);
                  setError("");
                }}
                placeholder="예: 물 마시기"
              />
            </FormField>

            <SegmentedControl options={TYPE_OPTIONS} value={type} onChange={setType} full />

            {isCountType ? (
              <FormField label="하루 목표">
                <View style={styles.goalRow}>
                  <Text style={styles.goalLabel}>목표</Text>
                  <Pressable
                    onPress={() => setGoalText((t) => stepGoalText(t, -1))}
                    style={[styles.round, styles.roundLine]}
                    accessibilityRole="button"
                    accessibilityLabel="목표 줄이기"
                  >
                    <Text style={styles.stepText}>−</Text>
                  </Pressable>
                  <TextInput
                    value={goalText}
                    onChangeText={(text) => {
                      setGoalText(text);
                      setError("");
                    }}
                    style={styles.goalInput}
                    accessibilityLabel="하루 목표 (숫자와 단위)"
                    maxLength={12}
                  />
                  <Pressable
                    onPress={() => setGoalText((t) => stepGoalText(t, 1))}
                    style={[styles.round, styles.roundPeach]}
                    accessibilityRole="button"
                    accessibilityLabel="목표 늘리기"
                  >
                    <Text style={styles.stepText}>+</Text>
                  </Pressable>
                </View>
                <Text style={styles.hint}>
                  {goal ? `‘${formatGoal(goal.goal, goal.unit)}’을 눌러 바로 고칠 수 있어요 · 예: 10쪽, 30분` : "예: 8잔, 10쪽, 30분 처럼 숫자와 단위를 적어 주세요"}
                </Text>
              </FormField>
            ) : null}

            <FormField label="반복">
              <View style={styles.presetRow}>
                {DAY_PRESETS.map((p) => {
                  const on = activePreset === p.key;
                  return (
                    <Pressable
                      key={p.key}
                      onPress={() => pickPreset(p.key)}
                      style={[styles.preset, on ? styles.presetOn : styles.presetOff]}
                      accessibilityRole="button"
                      accessibilityLabel={p.label}
                      accessibilityState={{ selected: on }}
                    >
                      <Text style={[styles.presetText, on && styles.presetTextOn]}>{p.label}</Text>
                    </Pressable>
                  );
                })}
              </View>
              <View style={styles.dayRow}>
                {WEEK_DAYS.map((d) => {
                  const on = days.includes(d.key);
                  return (
                    <Pressable
                      key={d.key}
                      onPress={() => toggleDay(d.key)}
                      style={[styles.day, on ? styles.dayOn : styles.dayOff]}
                      accessibilityRole="button"
                      accessibilityLabel={`${d.label}요일`}
                      accessibilityState={{ selected: on }}
                    >
                      <Text style={[styles.dayText, on ? styles.dayTextOn : styles.dayTextOff]}>{d.label}</Text>
                    </Pressable>
                  );
                })}
              </View>
            </FormField>

            <View style={styles.switchBox}>
              <View style={[styles.switchRow, styles.switchRowLine, styles.disabledRow]}>
                <View style={styles.switchText}>
                  <Text style={styles.switchTitle}>알림</Text>
                  <Text style={styles.switchSub}>아직 준비 중이에요</Text>
                </View>
                <Switch
                  value={alarm}
                  disabled
                  trackColor={{ false: colors.border, true: colors.success }}
                  thumbColor={colors.card}
                  accessibilityLabel="알림 (아직 준비 중이에요)"
                  accessibilityState={{ disabled: true }}
                />
              </View>
              <View style={styles.switchRow}>
                <View style={styles.switchText}>
                  <Text style={styles.switchTitle}>가족에게 보이기</Text>
                  <Text style={styles.switchSub}>끄면 내 탭에서만 보여요</Text>
                </View>
                <Switch
                  value={share}
                  onValueChange={setShare}
                  trackColor={{ false: colors.border, true: colors.success }}
                  thumbColor={colors.card}
                  accessibilityLabel="가족에게 보이기"
                />
              </View>
            </View>

            {error ? <Text style={styles.error}>{error}</Text> : null}
            <Pressable
              onPress={save}
              style={[styles.save, busy && styles.saveOff]}
              accessibilityRole="button"
              accessibilityLabel="저장하기"
              accessibilityState={{ disabled: busy }}
            >
              <Text style={styles.saveText}>저장</Text>
            </Pressable>
            {editing ? (
              <Pressable onPress={remove} style={styles.deleteButton} accessibilityRole="button" accessibilityLabel="이 항목 삭제">
                <Text style={styles.deleteText}>이 항목 삭제</Text>
              </Pressable>
            ) : null}
          </View>
        </ScrollView>
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: colors.background },
  content: { paddingBottom: spacing.xxl * 3 }, // 키보드가 올라와도 맨 아래 칸까지 스크롤해 볼 수 있게 넉넉히
  body: { paddingHorizontal: spacing.xxl, paddingTop: spacing.xl, gap: 14 },
  top: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", marginBottom: -7 },
  topActions: { flexDirection: "row", alignItems: "center", gap: spacing.lg },
  titleBox: { flexDirection: "row", alignItems: "center", marginLeft: -spacing.sm },
  title: { ...font.page, color: colors.text },
  cancel: { fontSize: 14, fontWeight: "500", color: colors.textMuted },
  hint: { ...font.caption, color: colors.textMuted },
  goalRow: {
    height: 56,
    paddingLeft: 16,
    paddingRight: 6,
    borderRadius: 14,
    borderWidth: 1,
    borderColor: colors.border,
    backgroundColor: colors.card,
    flexDirection: "row",
    alignItems: "center",
    gap: 4,
  },
  goalLabel: { flex: 1, fontSize: 16, color: colors.text },
  goalInput: {
    width: 88,
    height: 44,
    paddingVertical: 0,
    paddingHorizontal: 8,
    borderRadius: 10,
    borderWidth: 1,
    borderColor: colors.border,
    backgroundColor: colors.card,
    color: colors.text,
    fontSize: 17,
    fontWeight: "700",
    textAlign: "center",
    textAlignVertical: "center",
    includeFontPadding: false,
  },
  round: { width: 44, height: 44, borderRadius: 22, alignItems: "center", justifyContent: "center" },
  roundLine: { borderWidth: 1, borderColor: colors.border, backgroundColor: colors.background },
  roundPeach: { backgroundColor: colors.peach },
  stepText: { fontSize: 20, fontWeight: "700", color: colors.text },
  presetRow: { flexDirection: "row", flexWrap: "wrap", gap: 8, marginBottom: 6 },
  preset: { minHeight: 44, paddingHorizontal: 14, borderRadius: 22, justifyContent: "center" },
  presetOn: { backgroundColor: colors.text },
  presetOff: { borderWidth: 1, borderColor: colors.border, backgroundColor: colors.card },
  presetText: { fontSize: 14, fontWeight: "500", color: colors.text },
  presetTextOn: { fontWeight: "700", color: colors.background },
  dayRow: { flexDirection: "row", gap: 6 },
  day: { flex: 1, height: 44, borderRadius: 22, alignItems: "center", justifyContent: "center" },
  dayOn: { backgroundColor: colors.text },
  dayOff: { borderWidth: 1, borderColor: colors.border, backgroundColor: colors.card },
  dayText: { fontSize: 15 },
  dayTextOn: { color: colors.background, fontWeight: "700" },
  dayTextOff: { color: colors.text },
  switchBox: { borderRadius: radius.button, borderWidth: 1, borderColor: colors.border, backgroundColor: colors.card },
  switchRow: { minHeight: 64, paddingHorizontal: 16, flexDirection: "row", alignItems: "center", gap: 12 },
  switchRowLine: { borderBottomWidth: 1, borderBottomColor: colors.border },
  disabledRow: { opacity: 0.5 },
  switchText: { flex: 1, gap: 2 },
  switchTitle: { fontSize: 16, fontWeight: "500", color: colors.text },
  switchSub: { ...font.caption, color: colors.textSub },
  error: { fontSize: 14, color: colors.danger, textAlign: "center" },
  save: { minHeight: 56, borderRadius: radius.button, backgroundColor: colors.peach, alignItems: "center", justifyContent: "center" },
  saveOff: { opacity: 0.55 },
  saveText: { fontSize: 16, fontWeight: "700", color: colors.text },
  deleteButton: { height: 48, alignItems: "center", justifyContent: "center" },
  deleteText: { fontSize: 15, fontWeight: "500", color: colors.danger },
});
