import { Tabs, Text, Stack, Divider } from "@mantine/core";
import { GeneralSettings } from "./GeneralSettings";
import { PetSettings } from "./PetSettings";
import { VoiceSettings } from "./VoiceSettings";
import { AISettings } from "./AISettings";
import { DeviceSettings } from "./DeviceSettings";
import type { CharacterIdentityCopy } from "../types/characterPack";
import { DEFAULT_CHARACTER_COPY } from "../services/characterPackService";
import type { HermesDevice, HermesModelOption } from "../services/hermes/client";
import type { AiSettings } from "../types/settings";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { isTauriRuntime } from "../platform/runtime";

function AboutTab({ characterCopy }: { characterCopy: CharacterIdentityCopy }) {
  return (
    <Stack align="center" pt="xl" className="settings-about">
      <span className="settings-about-orbit" aria-hidden="true" />
      <Text size="xl" fw={700} className="settings-about-title">{characterCopy.title}</Text>
      <Text size="sm" c="dimmed">v1.5.2 · Hermes Companion</Text>
      <Divider my="md" />
      <Text size="sm" ta="center" lh={1.8}>
        {characterCopy.aboutDescription}
        <br />
        Hermes 共享记忆 · 中英语音对话 · 可切换角色
      </Text>
      <Divider my="md" />
      <Text size="xs" c="dimmed" ta="center">
        本项目为私人角色伴侣，不主张原角色或第三方素材权利。
        <br />
        仅供个人使用，请勿用于商业目的。
        <br />
        当前运行时仅连接 Hermes；仓库中保留的旧后端配置不会被应用加载。
      </Text>
    </Stack>
  );
}

function CloseButton({ onClick }: { onClick: () => void }) {
  return (
    <button
      onClick={onClick}
      className="settings-close"
      aria-label="关闭设置"
    >
      <span aria-hidden="true">×</span>
    </button>
  );
}

export function SettingsPanel({
  characterCopy = DEFAULT_CHARACTER_COPY,
  onClose,
  modelOptions = [],
  activeModel = "",
  modelStatus = "",
  onModelChange,
  onCompanionModeChange,
  gatewayContextKey,
  listDevices,
  revokeDevice,
  rotatePairingCode,
}: {
  characterCopy?: CharacterIdentityCopy;
  onClose?: () => void;
  modelOptions?: HermesModelOption[];
  activeModel?: string;
  modelStatus?: string;
  onModelChange?: (value: string) => void | Promise<void>;
  onCompanionModeChange?: (value: AiSettings["companionMode"]) => void | Promise<void>;
  gatewayContextKey?: string;
  listDevices?: (gatewayContextKey?: string) => Promise<HermesDevice[]>;
  revokeDevice?: (
    deviceId: number,
    deletePrivateData: boolean,
    gatewayContextKey?: string,
  ) => Promise<void>;
  rotatePairingCode?: (gatewayContextKey?: string) => Promise<string>;
}) {
  return (
    <div className="paimon-settings">
      {onClose && <CloseButton onClick={onClose} />}
      <header
        className="settings-header"
        onPointerDown={(event) => {
          if (!isTauriRuntime() || event.button !== 0) return;
          void getCurrentWindow().startDragging();
        }}
      >
        <span className="settings-emblem" aria-hidden="true" />
        <span className="settings-heading">
          <Text className="settings-title">{characterCopy.settingsTitle}</Text>
          <Text className="settings-subtitle">{characterCopy.settingsSubtitle}</Text>
        </span>
      </header>

      <Tabs defaultValue="general" color="celestial" className="settings-tabs">
        <Tabs.List className="settings-tab-list">
          <Tabs.Tab value="general">通用</Tabs.Tab>
          <Tabs.Tab value="pet">角色</Tabs.Tab>
          <Tabs.Tab value="voice">语音</Tabs.Tab>
          <Tabs.Tab value="ai">Hermes</Tabs.Tab>
          <Tabs.Tab value="devices">设备</Tabs.Tab>
          <Tabs.Tab value="about">关于</Tabs.Tab>
        </Tabs.List>

        <div className="settings-panel-scroll">
          <Tabs.Panel value="general"><GeneralSettings /></Tabs.Panel>
          <Tabs.Panel value="pet"><PetSettings /></Tabs.Panel>
          <Tabs.Panel value="voice"><VoiceSettings characterName={characterCopy.characterName} /></Tabs.Panel>
          <Tabs.Panel value="ai">
            <AISettings
              characterName={characterCopy.characterName}
              modelOptions={modelOptions}
              activeModel={activeModel}
              modelStatus={modelStatus}
              onModelChange={onModelChange}
              onCompanionModeChange={onCompanionModeChange}
            />
          </Tabs.Panel>
          <Tabs.Panel value="devices">
            <DeviceSettings
              gatewayContextKey={gatewayContextKey}
              listDevices={listDevices}
              revokeDevice={revokeDevice}
              rotatePairingCode={rotatePairingCode}
            />
          </Tabs.Panel>
          <Tabs.Panel value="about"><AboutTab characterCopy={characterCopy} /></Tabs.Panel>
        </div>
      </Tabs>
    </div>
  );
}
