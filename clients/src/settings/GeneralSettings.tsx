import { useRef, useState } from "react";
import { Button, Group, Select, Switch, Stack, Text } from "@mantine/core";
import { useSettingsStore } from "../stores/settingsStore";
import {
  createSettingsMigrationPackage,
  parseSettingsMigrationPackage,
} from "../services/settingsMigration";

/** Language options for the general settings */
const LANGUAGE_OPTIONS = [
  { value: "zh-CN", label: "中文" },
  { value: "en", label: "English" },
];

/** Theme options for the general settings */
const THEME_OPTIONS = [
  { value: "dark", label: "深色" },
  { value: "light", label: "浅色" },
  { value: "system", label: "跟随系统" },
];

/**
 * GeneralSettings provides language, theme, and autostart controls.
 * All values are read from and written to the settings store.
 */
export function GeneralSettings() {
  const general = useSettingsStore((s) => s.settings.general);
  const settings = useSettingsStore((s) => s.settings);
  const updateGeneral = useSettingsStore((s) => s.updateGeneral);
  const updatePetSettings = useSettingsStore((s) => s.updatePetSettings);
  const updateVoiceSettings = useSettingsStore((s) => s.updateVoiceSettings);
  const updateAiSettings = useSettingsStore((s) => s.updateAiSettings);
  const importInputRef = useRef<HTMLInputElement>(null);
  const [migrationStatus, setMigrationStatus] = useState("");

  const exportSettings = async () => {
    const serialized = JSON.stringify(createSettingsMigrationPackage(settings), null, 2);
    const file = new File([serialized], "PaimonPet-settings-1.5.0.json", {
      type: "application/json",
    });
    try {
      const shareData = { title: "PaimonPet 设置迁移", files: [file] };
      if (navigator.share && (!navigator.canShare || navigator.canShare(shareData))) {
        await navigator.share(shareData);
      } else {
        const url = URL.createObjectURL(file);
        const link = document.createElement("a");
        link.href = url;
        link.download = file.name;
        link.click();
        window.setTimeout(() => URL.revokeObjectURL(url), 0);
      }
      setMigrationStatus("设置迁移文件已导出；不含聊天、Cookie、配对凭据或 Gateway 地址。");
    } catch (reason) {
      if (reason instanceof DOMException && reason.name === "AbortError") return;
      setMigrationStatus(`导出失败：${String(reason)}`);
    }
  };

  const importSettings = async (file: File) => {
    try {
      const migration = parseSettingsMigrationPackage(await file.text());
      updateGeneral(migration.general);
      updatePetSettings(migration.pet);
      updateVoiceSettings(migration.voice);
      updateAiSettings(migration.interaction);
      setMigrationStatus("迁移设置已导入。聊天、配对状态和私密会话没有被导入。");
    } catch (reason) {
      setMigrationStatus(`导入失败：${String(reason)}`);
    } finally {
      if (importInputRef.current) importInputRef.current.value = "";
    }
  };

  return (
    <Stack gap="md">
      <Select
        label="界面语言"
        description="当前版本固定使用中文；英文界面尚未接入。"
        data={LANGUAGE_OPTIONS}
        value={general.language}
        disabled
      />

      <Select
        label="外观主题"
        data={THEME_OPTIONS}
        value={general.theme}
        onChange={(value) =>
          updateGeneral({ theme: (value as "dark" | "light" | "system") ?? general.theme })
        }
      />

      <Switch
        label="桌宠开机自启（未启用）"
        description="当前版本不会注册系统启动项，也不会自动加载本机语音模型。"
        checked={general.autostart}
        disabled
      />

      <Text size="xs" c="dimmed">
        手机端启动行为由 Android 系统管理；桌面端如需随系统启动，请暂时使用 Windows 启动项。
      </Text>

      <Switch
        label="全局静音"
        checked={general.muted}
        onChange={(event) =>
          updateGeneral({ muted: event.currentTarget.checked })
        }
      />

      <Stack gap="xs">
        <Text size="sm" fw={600}>卸载重装迁移</Text>
        <Text size="xs" c="dimmed">
          只迁移角色、皮肤、主题、缩放、位置、语音和视频交互偏好；不会导出聊天、Cookie、配对凭据、Gateway 地址或私密会话。
        </Text>
        <Group gap="xs">
          <Button size="xs" variant="light" onClick={() => { void exportSettings(); }}>
            导出迁移设置
          </Button>
          <Button size="xs" variant="default" onClick={() => importInputRef.current?.click()}>
            导入迁移设置
          </Button>
        </Group>
        <input
          ref={importInputRef}
          type="file"
          accept="application/json,.json"
          hidden
          onChange={(event) => {
            const file = event.currentTarget.files?.[0];
            if (file) void importSettings(file);
          }}
        />
        {migrationStatus && <Text size="xs" role="status">{migrationStatus}</Text>}
      </Stack>
    </Stack>
  );
}
