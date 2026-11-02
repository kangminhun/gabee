import { Ionicons } from "@expo/vector-icons";
import { Pressable, StyleSheet, Text, View } from "react-native";

import { colors, font, radius, spacing } from "@/theme";

import { dotsFor } from "../calendar";
import { DOT_COLOR, KIND, SELECTED_TODO_DOT, WEEKDAYS } from "../constants";
import { firstDayLabel } from "../lunar";
import { setLunarOn, useLunarOn } from "../lunar_setting";
import { fromDateKey, monthCells, formatYearMonth, weekOf } from "../utils/date";

const WEEK_FROM_MONDAY = [...WEEKDAYS.slice(1), WEEKDAYS[0]]; // 월~일
const chunk = (cells) => Array.from({ length: cells.length / 7 }, (_, i) => cells.slice(i * 7, i * 7 + 7));

/**
 * 월 달력. 날짜마다 점(약속 복숭아, 할 일 초록, 최대 3개)을 찍고 선택한 날짜는 갈색 바탕.
 * 아래 "음력" 칩을 켜면 매달 음력 1일(초하루)인 칸에만 "10.1" 같은 작은 글자가 붙는다(윤달은 "윤10.1"). 켜고 끈 값은 이 폰에 저장된다.
 * 월요일부터 시작하고, 접으면 선택한 날짜의 한 주(월~일) 한 줄만 보인다. 접기·펴기는 드래그가 아니라 버튼.
 * @param {{ selected: string, marks: Map<string, { appointment: number, todo: number }>, collapsed: boolean, onSelect: (dateKey: string) => void, onShift: (delta: number) => void, onToggleCollapse: () => void }} props
 *   onShift 는 펼침에서는 달, 접힘에서는 주 단위로 옮긴다(부모가 정한다).
 */
export default function MonthCalendar({ selected, marks, collapsed, onSelect, onShift, onToggleCollapse }) {
  const d = fromDateKey(selected);
  const cells = collapsed ? weekOf(selected) : monthCells(d.getFullYear(), d.getMonth() + 1);
  const lunarOn = useLunarOn();
  return (
    <View style={styles.card}>
      <View style={styles.header}>
        <Text style={styles.month}>{formatYearMonth(selected)}</Text>
        <View style={styles.right}>
          <View style={styles.legend}>
            <Legend color={DOT_COLOR} label="약속" />
            <Legend color={colors.success} label="할 일" />
          </View>
          <Pressable onPress={() => onShift(-1)} hitSlop={8} accessibilityLabel="이전">
            <Ionicons name="chevron-back" size={20} color={colors.textMuted} />
          </Pressable>
          <Pressable onPress={() => onShift(1)} hitSlop={8} accessibilityLabel="다음">
            <Ionicons name="chevron-forward" size={20} color={colors.textMuted} />
          </Pressable>
        </View>
      </View>
      <View style={styles.week}>
        {WEEK_FROM_MONDAY.map((name) => (
          <Text key={name} style={styles.weekday}>
            {name}
          </Text>
        ))}
      </View>
      {chunk(cells).map((row, index) => (
        <View key={index} style={styles.week}>
          {row.map((key, i) => (
            <Day key={key ?? `blank-${i}`} dateKey={key} selected={key === selected} mark={marks.get(key)} lunarOn={lunarOn} onSelect={onSelect} />
          ))}
        </View>
      ))}
      <View style={styles.handle}>
        <Pressable
          onPress={() => setLunarOn(!lunarOn)}
          style={[styles.handlePill, lunarOn && styles.lunarOn]}
          accessibilityRole="switch"
          accessibilityState={{ checked: lunarOn }}
          accessibilityLabel="음력 표시"
        >
          <View style={[styles.lunarPip, lunarOn && styles.lunarPipOn]} />
          <Text style={[styles.handleText, lunarOn && styles.lunarOnText]}>음력</Text>
        </Pressable>
        <Pressable onPress={onToggleCollapse} style={styles.handlePill} accessibilityRole="button">
          <View style={styles.handleBar} />
          <Text style={styles.handleText}>{collapsed ? "펴기" : "접기"}</Text>
        </Pressable>
      </View>
    </View>
  );
}

function Legend({ color, label }) {
  return (
    <View style={styles.legendItem}>
      <View style={[styles.legendDot, { backgroundColor: color }]} />
      <Text style={styles.legendText}>{label}</Text>
    </View>
  );
}

function Day({ dateKey, selected, mark, lunarOn, onSelect }) {
  if (!dateKey) return <View style={styles.cell} />;
  const first = lunarOn ? firstDayLabel(dateKey) : null;
  return (
    <Pressable onPress={() => onSelect(dateKey)} style={[styles.cell, styles.day, selected && styles.daySelected]}>
      <Text style={[styles.date, selected && styles.dateSelected]}>{fromDateKey(dateKey).getDate()}</Text>
      {lunarOn ? (
        <Text style={[styles.lunar, selected && styles.lunarSelected]} numberOfLines={1}>
          {first ?? " "}
        </Text>
      ) : null}
      <View style={styles.dots}>
        {dotsFor(mark).map((kind, i) => (
          <View
            key={i}
            style={[
              styles.dot,
              { backgroundColor: kind === KIND.appointment ? (selected ? colors.peach : DOT_COLOR) : selected ? SELECTED_TODO_DOT : colors.success },
            ]}
          />
        ))}
      </View>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  card: {
    gap: spacing.sm,
    paddingTop: 14,
    paddingBottom: spacing.md,
    paddingHorizontal: spacing.md,
    backgroundColor: colors.card,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: radius.card,
    shadowColor: colors.text,
    shadowOpacity: 0.04,
    shadowRadius: 8,
    shadowOffset: { width: 0, height: 2 },
    elevation: 1,
  },
  header: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingHorizontal: 6 },
  month: { ...font.title, color: colors.text },
  right: { flexDirection: "row", alignItems: "center", gap: spacing.md },
  legend: { flexDirection: "row", gap: spacing.sm },
  legendItem: { flexDirection: "row", alignItems: "center", gap: 4 },
  legendDot: { width: 6, height: 6, borderRadius: 3 },
  legendText: { fontSize: 12, color: colors.textMuted },
  week: { flexDirection: "row" },
  weekday: { flex: 1, textAlign: "center", ...font.caption, color: colors.textMuted, paddingBottom: 2 },
  cell: { flex: 1 },
  day: { alignItems: "center", gap: 1, paddingTop: 5, paddingBottom: 4, borderRadius: 14 },
  daySelected: { backgroundColor: colors.text },
  date: { fontSize: 15, color: colors.text },
  dateSelected: { color: colors.background },
  dots: { flexDirection: "row", gap: 2, height: 5 },
  dot: { width: 4, height: 4, borderRadius: 2 },
  handle: { flexDirection: "row", justifyContent: "center", alignItems: "center", gap: spacing.sm, paddingTop: 2 },
  handlePill: {
    flexDirection: "row",
    alignItems: "center",
    gap: 6,
    paddingVertical: 3,
    paddingLeft: 10,
    paddingRight: spacing.md,
    borderRadius: radius.pill,
    borderWidth: 1,
    borderColor: colors.border,
  },
  handleBar: { width: 12, height: 3, borderRadius: 3, backgroundColor: colors.textMuted },
  handleText: { fontSize: 12, color: colors.textMuted },
  lunarOn: { backgroundColor: colors.surfaceStrong, borderColor: colors.surfaceStrong },
  lunarOnText: { color: colors.text, fontWeight: "700" },
  lunarPip: { width: 8, height: 8, borderRadius: 4, borderWidth: 1.5, borderColor: colors.textMuted },
  lunarPipOn: { backgroundColor: colors.accent, borderColor: colors.accent },
  lunar: { fontSize: 9, lineHeight: 11, color: colors.accent, fontWeight: "700", letterSpacing: -0.2 },
  lunarSelected: { color: colors.surfaceStrong },
});
