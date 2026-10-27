import { Ionicons } from "@expo/vector-icons";
import { StyleSheet, View } from "react-native";

import { colors } from "@/theme";

/** 가비(AI) 아바타: 사람 아바타와 구분되는 반짝이 동그라미. */
export default function AssistantAvatar({ size = 36 }) {
  return (
    <View style={[styles.circle, { width: size, height: size, borderRadius: size / 2 }]} accessibilityElementsHidden importantForAccessibility="no-hide-descendants">
      <Ionicons name="sparkles" size={Math.round(size * 0.5)} color={colors.accent} />
    </View>
  );
}

const styles = StyleSheet.create({
  circle: { alignItems: "center", justifyContent: "center", backgroundColor: colors.honeySoft, borderWidth: 1, borderColor: colors.border },
});
