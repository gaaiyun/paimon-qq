import { useCallback, useEffect, useState } from "react";
import { Button, Group, Slider, Stack, Switch, Text } from "@mantine/core";
import { invoke } from "@tauri-apps/api/core";
import { useSettingsStore } from "../stores/settingsStore";
import { isTauriRuntime } from "../platform/runtime";
import { resolveHermesBaseUrl } from "../services/hermes/client";

interface GptSovitsStatus {
  running: boolean;
  state: "running" | "loading" | "stopped";
  provider?: string | null;
}

type VoiceNodeHealth = "checking" | "connected" | "unavailable";

interface GatewayHealth {
  voice_worker_connected?: boolean;
  voice_ready?: boolean;
  voice_cloud_enabled?: boolean;
  voice_cloud_profiles?: string[];
}

/**
 * VoiceSettings provides controls for audio input/output devices,
 * volume levels, push-to-talk key, and continuous listening.
 * All values are read from and written to the settings store.
 */
export function VoiceSettings({ characterName = "当前角色" }: { characterName?: string } = {}) {
  const voice = useSettingsStore((s) => s.settings.voice);
  const ai = useSettingsStore((s) => s.settings.ai);
  const updateVoice = useSettingsStore((s) => s.updateVoiceSettings);
  const desktop = isTauriRuntime();
  const [gptStatus, setGptStatus] = useState<GptSovitsStatus>({
    running: false,
    state: "stopped",
  });
  const [gptBusy, setGptBusy] = useState(false);
  const [gptMessage, setGptMessage] = useState<string | null>(null);
  const [voiceNodeHealth, setVoiceNodeHealth] = useState<VoiceNodeHealth>("checking");
  const [cloudVoiceAvailable, setCloudVoiceAvailable] = useState<boolean | null>(null);
  const [asrChecking, setAsrChecking] = useState(false);
  const [asrMessage, setAsrMessage] = useState<string | null>(null);

  const refreshGptStatus = useCallback(async () => {
    if (!desktop) return;
    try {
      setGptStatus(await invoke<GptSovitsStatus>("gptsovits_status"));
    } catch {
      setGptStatus({ running: false, state: "stopped" });
    }
  }, [desktop]);

  useEffect(() => {
    if (!desktop) return;
    void refreshGptStatus();
    const timer = window.setInterval(() => void refreshGptStatus(), 3_000);
    return () => window.clearInterval(timer);
  }, [desktop, refreshGptStatus]);

  const refreshVoiceNodeHealth = useCallback(async () => {
    try {
      const gateway = resolveHermesBaseUrl(ai.hermesGatewayUrl);
      const response = await fetch(`${gateway}/health`, {
        credentials: "include",
        headers: { "X-Paimon-Client": "pet" },
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const health = await response.json() as GatewayHealth;
      setVoiceNodeHealth(health.voice_worker_connected ? "connected" : "unavailable");
      const cloudFieldsPresent = "voice_cloud_enabled" in health || "voice_ready" in health;
      setCloudVoiceAvailable(cloudFieldsPresent
        ? Boolean(
          health.voice_ready
          && health.voice_cloud_enabled
          && (health.voice_cloud_profiles?.length ?? 0) > 0,
        )
        : null);
    } catch {
      setVoiceNodeHealth("unavailable");
      setCloudVoiceAvailable(null);
    }
  }, [ai.hermesGatewayUrl]);

  useEffect(() => {
    setVoiceNodeHealth("checking");
    void refreshVoiceNodeHealth();
    const timer = window.setInterval(() => void refreshVoiceNodeHealth(), 5_000);
    return () => window.clearInterval(timer);
  }, [refreshVoiceNodeHealth]);

  const handleStartGpt = async () => {
    setGptBusy(true);
    setGptMessage(null);
    try {
      setGptMessage(await invoke<string>("start_gptsovits"));
      setGptStatus({ running: false, state: "loading", provider: "gpt-sovits-v4" });
    } catch (error) {
      setGptMessage(String(error));
    } finally {
      setGptBusy(false);
    }
  };

  const handleStopGpt = async () => {
    setGptBusy(true);
    setGptMessage(null);
    try {
      setGptMessage(await invoke<string>("stop_gptsovits"));
      setGptStatus({ running: false, state: "stopped" });
    } catch (error) {
      setGptMessage(String(error));
    } finally {
      setGptBusy(false);
    }
  };

  const handleCheckAsr = async () => {
    setAsrChecking(true);
    setAsrMessage(null);
    try {
      const gateway = resolveHermesBaseUrl(ai.hermesGatewayUrl);
      const response = await fetch(`${gateway}/api/asr/status`, {
        credentials: "include",
        headers: { "X-Paimon-Client": "pet" },
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const status = await response.json() as { available?: boolean };
      setAsrMessage(status.available
        ? "本机 Whisper 识别节点在线；系统识别不可用时会自动回退。"
        : "本机 Whisper 识别节点未在线；当前只能使用系统语音识别。"
      );
    } catch (error) {
      setAsrMessage(`语音输入自检失败：${String(error)}`);
    } finally {
      setAsrChecking(false);
    }
  };

  const statusLabel = gptStatus.running
    ? "已启动 · 本机 GPU"
    : gptStatus.state === "loading"
      ? "正在加载模型…"
      : "已停止 · 使用当前角色回退";

  const preferenceStatus = voice.usePairedComputerVoiceNode
    ? voiceNodeHealth
    : "disabled";
  const preferenceStatusLabel = {
    disabled: "未启用",
    checking: "检测中",
    connected: "已连接",
    unavailable: "不可用",
  }[preferenceStatus];
  const effectiveVoiceLabel = cloudVoiceAvailable === true
    ? (preferenceStatus === "connected" ? "本机优先 · Noiz 在线" : "Noiz 在线")
    : cloudVoiceAvailable === false
      ? "云端语音不可用"
      : preferenceStatusLabel;
  const preferenceStatusClass = cloudVoiceAvailable === true || preferenceStatus === "connected"
    ? "running"
    : preferenceStatus === "checking"
      ? "loading"
      : "stopped";
  const requestLinkLabel = desktop
    ? "桌面客户端 → Gateway（按此开关选择语音引擎优先级）"
    : "手机 → Gateway（按此开关选择语音引擎优先级）";
  const nodeLinkLabel = voiceNodeHealth === "connected"
    ? "Gateway ↔ 已配对电脑本地语音节点（在线）"
    : voiceNodeHealth === "checking"
      ? "Gateway ↔ 已配对电脑本地语音节点（检测中）"
      : "Gateway ↔ 已配对电脑本地语音节点（未连接）";
  const preferenceSummary = voice.usePairedComputerVoiceNode
    ? "开启时：配对电脑 GPT-SoVITS 优先，Noiz 回退。"
    : "关闭时：Noiz 优先，配对电脑 GPT-SoVITS 回退。";
  const unavailableFallback = voice.usePairedComputerVoiceNode && voiceNodeHealth === "unavailable"
    ? "配对节点当前不可用，本次语音会自动回退 Noiz。"
    : "";

  return (
    <Stack gap="md">
      <div className="settings-voice-engine">
        <div className="settings-voice-engine__header">
          <div>
            <Text size="sm" fw={700}>GPT-SoVITS 高质量语音</Text>
            <Text size="xs" className="settings-voice-engine__hint">
              当前角色：{characterName}；当前音色档案：{voice.voiceProfile}
            </Text>
          </div>
          <span
            className={`settings-voice-engine__status settings-voice-engine__status--${preferenceStatusClass}`}
          >
            {effectiveVoiceLabel}
          </span>
        </div>

        <Switch
          mt="sm"
          label="优先使用已配对电脑上的 GPT-SoVITS"
          checked={voice.usePairedComputerVoiceNode}
          onChange={(event) => updateVoice({
            usePairedComputerVoiceNode: event.currentTarget.checked,
          })}
        />
        <Text size="xs" mt="xs" className="settings-voice-engine__hint">
          当前请求链路：{requestLinkLabel}。
        </Text>
        <Text size="xs" className="settings-voice-engine__hint">
          本地节点链路：{nodeLinkLabel}。
        </Text>
        <Text size="xs" mt="xs" className="settings-voice-engine__hint">
          {preferenceSummary} {unavailableFallback}
        </Text>
        <Text size="xs" className="settings-voice-engine__hint">
          此开关只保存当前客户端偏好，不会在手机本机加载模型，也不会自动启动、远程启动或设置开机自启。
          手机只保存配对会话，不保存 Noiz 密钥或语音节点凭据。
        </Text>

        {desktop && (
          <>
            <Text size="xs" mt="xs" className="settings-voice-engine__hint">
              本机节点：{statusLabel}。只在按下按钮后启动。
            </Text>
            <Group grow mt="sm">
              <Button
                onClick={() => void handleStartGpt()}
                loading={gptBusy && !gptStatus.running}
                disabled={gptStatus.running || gptStatus.state === "loading"}
              >
                启动高质量语音
              </Button>
              <Button
                variant="default"
                onClick={() => void handleStopGpt()}
                loading={gptBusy && gptStatus.running}
                disabled={!gptStatus.running && gptStatus.state !== "loading"}
              >
                停止并回退
              </Button>
            </Group>
            {gptMessage && <Text size="xs" mt="xs">{gptMessage}</Text>}
          </>
        )}
      </div>

      <div className="settings-callout">
        <span aria-hidden="true">●</span>
        <span>
          语音输入只在手动点击后开启。优先使用系统识别；不可用时录音会经 Gateway 交给本机 Whisper，
          最长 30 秒，处理后立即删除，不会后台持续聆听。
        </span>
      </div>

      <div className="settings-voice-engine">
        <div className="settings-voice-engine__header">
          <div>
            <Text size="sm" fw={700}>语音输入链路自检</Text>
            <Text size="xs" className="settings-voice-engine__hint">
              检查 Gateway 与本机识别节点，不会录音或调用 TTS。
            </Text>
          </div>
          <Button size="xs" variant="default" loading={asrChecking} onClick={() => void handleCheckAsr()}>
            检查
          </Button>
        </div>
        {asrMessage && <Text size="xs" mt="xs">{asrMessage}</Text>}
      </div>

      <div className="settings-slider-field">
        <div className="settings-field-label">
          <span>播放音量</span>
          <span>{Math.round(voice.outputVolume * 100)}%</span>
        </div>
        <Slider
          min={0}
          max={100}
          step={1}
          value={Math.round(voice.outputVolume * 100)}
          onChange={(value) => updateVoice({ outputVolume: value / 100 })}
          marks={[
            { value: 0, label: "0" },
            { value: 50, label: "50" },
            { value: 100, label: "100" },
          ]}
        />
      </div>

    </Stack>
  );
}
