import { Ionicons } from "@expo/vector-icons";
import { Pressable, StyleSheet, Text, View } from "react-native";

import { colors, font } from "@/theme";

import { ROW_HEIGHT, isCount, isDone, itemSubText } from "../logic";

/**
 * 데일리 체크 항목 한 줄. 줄 높이는 ROW_HEIGHT 로 고정이다(끌기 계산과 맞춘다).
 * - 내 탭: 왼쪽에 손잡이(handle, SortableList 가 준다), 한 번 체크는 체크 버튼, 횟수 세기는 − 횟수 + 버튼.
 * - 가족 탭(family): 손잡이 없이 보기만 한다(완료·기록 없음·횟수 표시).
 * @param {{ item: object, entry?: object, family?: boolean, handle?: import("react").ReactNode,
 *   onCheck?: () => void, onStep?: (delta: number) => void }} props
 */
export default function DailyRow({ item, entry, family = false, handle = null, onCheck, onStep }) {
  const done = isDone(item, entry);
  const count = isCount(item);
  const sub = itemSubText(item, entry, { family });

  return (
    <View style={[styles.row, handle ? styles.rowWithHandle : styles.rowPlain]} accessibilityLabel={`${item.name}, ${sub}`}>
      {handle}
      <View style={styles.text}>
        <Text style={styles.name} numberOfLines={1}>
          {item.name}
        </Text>
        <Text style={styles.sub} numberOfLines={1}>
          {sub}
        </Text>
      </View>

      {family ? (
        count ? (
          <View style={[styles.pill, styles.pillSoft]}>
            <Text style={styles.pillText}>{`${entry?.count ?? 0}/${item.goal}`}</Text>
          </View>
        ) : done ? (
          <View style={[styles.pill, styles.pillDone]}>
            <Text style={styles.pillDoneText}>완료</Text>
          </View>
        ) : (
          <View style={[styles.pill, styles.pillEmpty]}>
            <Text style={styles.pillEmptyText}>기록 없음</Text>
          </View>
        )
      ) : count ? (
        <View style={styles.stepGroup}>
          <Pressable
            onPress={() => onStep?.(-1)}
            style={[styles.roundButton, styles.roundLine]}
            accessibilityRole="button"
            accessibilityLabel={`${item.name} 한 번 빼기`}
          >
            <Text style={styles.stepText}>−</Text>
          </Pressable>
          <Text style={[styles.countText, done && styles.countDone]}>{`${entry?.count ?? 0}/${item.goal}`}</Text>
          <Pressable
            onPress={() => onStep?.(1)}
            style={[styles.roundButton, styles.roundPeach]}
            accessibilityRole="button"
            accessibilityLabel={`${item.name} 한 번 더하기`}
          >
            <Text style={styles.stepText}>+</Text>
          </Pressable>
        </View>
      ) : (
        <Pressable
          onPress={onCheck}
          style={[styles.roundButton, done ? styles.checkDone : styles.roundLine]}
          accessibilityRole="button"
          accessibilityLabel={done ? `${item.name} 완료 취소` : `${item.name} 완료로 표시`}
          accessibilityState={{ checked: done }}
        >
          {done ? <Ionicons name="checkmark" size={22} color={colors.onDark} /> : null}
        </Pressable>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  row: {
    height: ROW_HEIGHT,
    paddingVertical: 0,
    paddingRight: 14,
    borderRadius: 16,
    borderWidth: 1,
    borderColor: colors.border,
    backgroundColor: colors.card,
    flexDirection: "row",
    alignItems: "center",
    gap: 10,
  },
  rowWithHandle: { paddingLeft: 4 },
  rowPlain: { paddingLeft: 18 },
  text: { flex: 1, gap: 2 },
  name: { ...font.cardTitle, fontSize: 17, color: colors.text },
  sub: { ...font.caption, fontSize: 14, color: colors.textSub },
  roundButton: {
    width: 44,
    height: 44,
    borderRadius: 22,
    alignItems: "center",
    justifyContent: "center",
  },
  roundLine: { borderWidth: 1, borderColor: colors.border, backgroundColor: colors.background },
  roundPeach: { backgroundColor: colors.peach },
  checkDone: { backgroundColor: colors.success },
  stepGroup: { flexDirection: "row", alignItems: "center", gap: 6 },
  stepText: { fontSize: 20, color: colors.text, fontWeight: "700" },
  countText: { minWidth: 40, textAlign: "center", fontSize: 16, fontWeight: "700", color: colors.text },
  countDone: { color: colors.success },
  pill: { paddingHorizontal: 12, paddingVertical: 6, borderRadius: 999 },
  pillDone: { backgroundColor: colors.success },
  pillDoneText: { ...font.caption, fontSize: 14, fontWeight: "700", color: colors.onDark },
  pillEmpty: { backgroundColor: colors.surface },
  pillEmptyText: { ...font.caption, fontSize: 14, fontWeight: "500", color: colors.textSub },
  pillSoft: { backgroundColor: colors.surfaceStrong },
  pillText: { ...font.caption, fontSize: 14, fontWeight: "700", color: colors.text },
});
