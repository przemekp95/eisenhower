import React from 'react';
import { Pressable, Switch, Text, TextInput, View } from 'react-native';
import styles from '../styles/appStyles';

export default function TaskComposer({
  newTask,
  onChangeTask,
  onAddTask,
  onSuggest,
  onScan,
  onOpenAITools,
  suggestDisabled,
  scanDisabled,
  toolsDisabled,
  t,
}) {
  const title = newTask.title.trim();
  const description = newTask.description.trim();
  const prefix = '\nContext: ';
  const available = Math.max(0, 500 - Array.from(title).length - prefix.length);
  const context = Array.from(description.slice(0, 1000)).slice(0, available).join('').trimEnd();
  const label = context === description ? t.suggestWithDescription : t.suggestWithExcerpt;
  return (
    <View style={styles.form}>
      <TextInput
        accessibilityLabel={t.titlePlaceholder}
        value={newTask.title}
        onChangeText={(value) => onChangeTask('title', value)}
        placeholder={t.titlePlaceholder}
        placeholderTextColor="#94a3b8"
        style={styles.input}
      />
      <TextInput
        accessibilityLabel={t.descriptionPlaceholder}
        value={newTask.description}
        onChangeText={(value) => onChangeTask('description', value)}
        placeholder={t.descriptionPlaceholder}
        placeholderTextColor="#94a3b8"
        style={styles.input}
      />
      <View style={styles.switchRow}>
        <Text style={styles.switchLabel}>{t.urgent}</Text>
        <Switch
          testID="new-task-urgent-switch"
          value={newTask.urgent}
          accessibilityLabel={t.urgent}
          onValueChange={(value) => onChangeTask('urgent', value)}
        />
      </View>
      <View style={styles.switchRow}>
        <Text style={styles.switchLabel}>{t.important}</Text>
        <Switch
          testID="new-task-important-switch"
          value={newTask.important}
          accessibilityLabel={t.important}
          onValueChange={(value) => onChangeTask('important', value)}
        />
      </View>
      <View style={styles.actions}>
        <Pressable testID="add-task-button" accessibilityRole="button" accessibilityLabel={t.addTask} onPress={onAddTask} style={styles.primaryButton}>
          <Text style={styles.primaryButtonText}>{t.addTask}</Text>
        </Pressable>
        <Pressable
          testID="suggest-task-button"
          accessibilityRole="button"
          accessibilityLabel={t.suggest}
          accessibilityState={{ disabled: suggestDisabled }}
          onPress={() => onSuggest()}
          disabled={suggestDisabled}
          style={[styles.secondaryButton, suggestDisabled && styles.disabledButton]}
        >
          <Text style={styles.secondaryButtonText}>{t.suggest}</Text>
        </Pressable>
        {title && context ? (
          <Pressable
            testID="suggest-context-button"
            accessibilityRole="button"
            accessibilityLabel={label}
            accessibilityState={{ disabled: suggestDisabled }}
            onPress={() => onSuggest(prefix + context)}
            disabled={suggestDisabled}
            style={[styles.secondaryButton, suggestDisabled && styles.disabledButton]}
          >
            <Text style={styles.secondaryButtonText}>{label}</Text>
          </Pressable>
        ) : null}
        <Pressable
          testID="scan-task-button"
          accessibilityRole="button"
          accessibilityLabel={t.scan}
          accessibilityState={{ disabled: scanDisabled }}
          onPress={onScan}
          disabled={scanDisabled}
          style={[styles.secondaryButton, scanDisabled && styles.disabledButton]}
        >
          <Text style={styles.secondaryButtonText}>{t.scan}</Text>
        </Pressable>
        <Pressable
          testID="open-ai-tools-button"
          accessibilityRole="button"
          accessibilityLabel={t.aiTools}
          accessibilityState={{ disabled: toolsDisabled }}
          onPress={onOpenAITools}
          disabled={toolsDisabled}
          style={[styles.toolsButton, toolsDisabled && styles.disabledButton]}
        >
          <Text style={styles.toolsButtonText}>{t.aiTools}</Text>
        </Pressable>
      </View>
    </View>
  );
}
