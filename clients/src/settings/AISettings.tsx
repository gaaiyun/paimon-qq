import { Select, Stack, Text, TextInput } from "@mantine/core";
import { useSettingsStore } from "../stores/settingsStore";
import type { HermesModelOption } from "../services/hermes/client";
import type { AiSettings } from "../types/settings";

/** Hermes is the single Agent and memory source for every character client. */
export function AISettings({
  characterName = "当前角色",
  modelOptions = [],
  activeModel = "",
  modelStatus = "",
  onModelChange,
  onCompanionModeChange,
}: {
  characterName?: string;
  modelOptions?: HermesModelOption[];
  activeModel?: string;
  modelStatus?: string;
  onModelChange?: (value: string) => void | Promise<void>;
  onCompanionModeChange?: (value: AiSettings["companionMode"]) => void | Promise<void>;
} = {}) {
  const ai = useSettingsStore((state) => state.settings.ai);
  const updateAi = useSettingsStore((state) => state.updateAiSettings);

  return (
    <Stack gap="md">
      <Text size="sm" fw={600} className="settings-section-title">
        Hermes Agent
      </Text>

      <div className="settings-callout">
        <span aria-hidden="true">✦</span>
        <span>
          当前固定使用阿里云 Hermes Agent。电脑和手机接入同一个 canonical session，
          飞书入口使用同一个 Hermes Agent、长期记忆库和工具，不会创建第二套{characterName}记忆。
        </span>
      </div>

      <TextInput
        label="角色网关地址"
        placeholder="手机网页留空；桌面可填写可信的 HTTPS 地址"
        description="留空时使用当前站点。设备只保存配对凭据，不保存 Hermes 密码。"
        value={ai.hermesGatewayUrl}
        onChange={(event) => updateAi({ hermesGatewayUrl: event.currentTarget.value })}
      />

      <Select
        label="Hermes 会话模型"
        description="切换作用于同一个 canonical session；后续文字、图片和工具回合都会使用该模型。"
        placeholder={modelOptions.length > 0 ? "选择模型" : "连接 Hermes 后读取可用模型"}
        searchable
        nothingFoundMessage="服务器没有返回已认证模型"
        data={modelOptions.map((option) => ({ value: option.value, label: option.label }))}
        value={activeModel || null}
        onChange={(value) => { if (value) void onModelChange?.(value); }}
        disabled={!onModelChange || modelOptions.length === 0}
      />
      {modelStatus && <Text size="xs" c="dimmed">{modelStatus}</Text>}

      <Select
        label="陪伴模式"
        description="调整当前对话侧重点；设备隔离的私密陪伴使用所选独立会话的服务端模型。"
        data={[
          { value: "general", label: "综合陪伴" },
          { value: "study", label: "学习陪伴" },
          { value: "work", label: "工作陪伴" },
          { value: "life", label: "生活陪伴" },
          { value: "private", label: "私密陪伴（仅限成年人）" },
          { value: "finance-private", label: "金融私密陪伴（仅限成年人）" },
        ]}
        value={ai.companionMode}
        onChange={(value) => {
          if (value) void onCompanionModeChange?.(value as typeof ai.companionMode);
        }}
        disabled={!onCompanionModeChange}
      />

      <Select
        label="私密陪伴会话"
        description="独立对话按设备隔离，不接入 Hermes 记忆或工具；共享主对话会继续使用 canonical 上下文。"
        data={[
          { value: "isolated", label: "设备隔离私密对话（推荐）" },
          { value: "canonical", label: "继续当前共享主对话" },
        ]}
        value={ai.privateSessionPolicy}
        onChange={(value) => {
          if (value) updateAi({ privateSessionPolicy: value as typeof ai.privateSessionPolicy });
        }}
      />

      <div className="settings-memory-card">
        <Text size="sm" fw={700}>会话边界</Text>
        <Text size="xs" c="dimmed" mt={4}>
          共享主对话连接 Hermes 的长期记忆、工具权限和任务状态。设备隔离私密对话独立保存，
          不接入 Hermes 记忆或工具；更换皮肤或语音提供商不会改变这一边界。
        </Text>
      </div>

      <div className="settings-callout">
        <span aria-hidden="true">♫</span>
        <span>
          桌面端手动启动 GPT-SoVITS 后可使用本机{characterName}音色；未启动时自动使用角色对应的 Noiz 档案。
          两条语音链路只负责朗读，不保存独立记忆。
        </span>
      </div>
    </Stack>
  );
}
