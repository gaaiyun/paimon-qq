import { useEffect, useState } from "react";
import { Select, Slider, Switch, Stack, Text } from "@mantine/core";
import { useSettingsStore } from "../stores/settingsStore";
import {
  loadCharacterPackCatalog,
  resolveCharacterPack,
  selectableCharacterPacks,
} from "../services/characterPackService";
import type { CharacterPackCatalog } from "../types/characterPack";
import { loadSkinCatalog } from "../services/skinService";
import type { SkinCatalogEntry } from "../types/skin";

/**
 * PetSettings provides controls for scale, always-on-top, and click-through behavior.
 * All values are read from and written to the settings store.
 */
export function PetSettings() {
  const pet = useSettingsStore((s) => s.settings.pet);
  const updatePet = useSettingsStore((s) => s.updatePetSettings);
  const applyCharacterPack = useSettingsStore((s) => s.applyCharacterPack);
  const [catalog, setCatalog] = useState<CharacterPackCatalog | null>(null);
  const [skinCatalog, setSkinCatalog] = useState<SkinCatalogEntry[]>([]);
  const [packError, setPackError] = useState("");

  useEffect(() => {
    void Promise.all([loadCharacterPackCatalog(), loadSkinCatalog()])
      .then(([nextCatalog, nextSkins]) => {
        setCatalog(nextCatalog);
        setSkinCatalog(nextSkins);
      })
      .catch((error) => setPackError(String(error)));
  }, []);

  const packs = catalog
    ? selectableCharacterPacks(catalog, pet.showExperimentalCharacterPacks)
    : [];
  const activePack = catalog?.packs.find((pack) => pack.id === pet.characterPackId);
  const activeTheme = catalog?.themes.find((theme) => theme.id === pet.themeId);
  const activeVoice = catalog?.voiceProfiles.find(
    (profile) => profile.id === activePack?.binding.voiceProfile,
  );
  const activeSkinIds = activePack?.skinIds?.length
    ? activePack.skinIds
    : activePack ? [activePack.binding.skinId] : [];
  const activeSkins = activeSkinIds
    .map((id) => skinCatalog.find((skin) => skin.id === id))
    .filter((skin): skin is SkinCatalogEntry => Boolean(skin));
  const selectedSkinId = activeSkins.some((skin) => skin.id === pet.skinId)
    ? pet.skinId
    : activePack?.binding.skinId;

  return (
    <Stack gap="md">
      <Select
        label="角色包"
        description="一次切换皮肤、角色主题和音色档案；Hermes 会话保持不变。"
        data={packs.map((pack) => ({ value: pack.id, label: pack.displayName }))}
        value={packs.some((pack) => pack.id === pet.characterPackId) ? pet.characterPackId : null}
        onChange={(value) => {
          if (!value || !catalog) return;
          try {
            const resolved = resolveCharacterPack(catalog, value);
            applyCharacterPack(resolved);
            setPackError("");
          } catch (error) {
            setPackError(error instanceof Error ? error.message : "角色包切换失败，请稍后重试。");
          }
        }}
      />
      {packError && <Text size="xs" c="red">{packError}</Text>}
      {activeSkins.length > 1 && activePack && (
        <div className="skin-picker-field">
          <Text size="sm" fw={500}>角色皮肤</Text>
          <Text size="xs" c="dimmed">
            切换同一角色的服装与动作素材，不改变主题、音色或 Hermes 会话。
          </Text>
          <div
            className="skin-picker-scroll"
            role="region"
            aria-label="角色皮肤选项"
            tabIndex={0}
          >
            <div className="skin-picker-grid" role="group" aria-label="可选角色皮肤">
              {activeSkins.map((skin) => (
                <button
                  key={skin.id}
                  type="button"
                  className="skin-picker-card"
                  aria-pressed={selectedSkinId === skin.id}
                  onClick={() => updatePet({ skinId: skin.id })}
                >
                  <span className="skin-picker-preview" aria-hidden="true">
                    <img src={skin.preview} alt="" />
                  </span>
                  <span className="skin-picker-name">{skin.displayName}</span>
                  <span className="skin-picker-check" aria-hidden="true">✓</span>
                </button>
              ))}
            </div>
          </div>
        </div>
      )}
      {activeTheme && activeVoice && (
        <Text size="xs" c="dimmed">
          当前绑定：{activeTheme.displayName} · {activeVoice.displayName}音色
        </Text>
      )}

      <Switch
        label="显示实验角色包"
        description="实验皮肤尚未通过正式视觉验收，可能有色边或动作一致性问题。"
        checked={pet.showExperimentalCharacterPacks}
        onChange={(event) => updatePet({
          showExperimentalCharacterPacks: event.currentTarget.checked,
        })}
      />

      <div className="settings-slider-field">
        <div className="settings-field-label">
          <span>宠物大小</span>
          <span>{pet.scale.toFixed(1)}×</span>
        </div>
        <Slider
          min={0.5}
          max={2.0}
          step={0.1}
          value={pet.scale}
          onChange={(value) => updatePet({ scale: value })}
          marks={[
            { value: 0.5, label: "0.5x" },
            { value: 1.0, label: "1.0x" },
            { value: 1.5, label: "1.5x" },
            { value: 2.0, label: "2.0x" },
          ]}
        />
      </div>

      <div className="settings-slider-field">
        <div className="settings-field-label">
          <span>动作速度</span>
          <span>{pet.animationSpeed.toFixed(1)}×</span>
        </div>
        <Slider
          min={0.5}
          max={2.0}
          step={0.1}
          value={pet.animationSpeed}
          onChange={(value) => updatePet({ animationSpeed: value })}
          marks={[
            { value: 0.5, label: "悠闲" },
            { value: 1.0, label: "正常" },
            { value: 1.5, label: "活泼" },
            { value: 2.0, label: "飞快" },
          ]}
        />
        <Text size="xs" c="dimmed" mt={6}>
          同时调整眨眼、挥手、思考、说话和跑动等全部动作节奏。
        </Text>
      </div>

      <Switch
        label="始终置顶"
        checked={pet.alwaysOnTop}
        onChange={(event) =>
          updatePet({ alwaysOnTop: event.currentTarget.checked })
        }
      />

      <Switch
        label="点击穿透"
        checked={pet.clickThrough}
        onChange={(event) =>
          updatePet({ clickThrough: event.currentTarget.checked })
        }
      />
    </Stack>
  );
}
