export type CharacterPackStatus = "stable" | "experimental" | "draft";

export interface CharacterThemeProfile {
  id: string;
  displayName: string;
  accent: string;
  accentDeep: string;
  surface?: string;
  surfaceDeep?: string;
  cream?: string;
  pearl?: string;
  gold?: string;
  goldLight?: string;
  text?: string;
  subtle?: string;
}

export interface CharacterVoiceProfile {
  id: string;
  displayName: string;
  enginePolicy:
    | "gateway-with-local-fallback"
    | "noiz-cloud-first-gptsovits-fallback"
    | "gptsovits-local"
    | "unconfigured";
}

export interface CharacterPackBinding {
  skinId: string;
  themeId: string;
  voiceProfile: string;
}

export interface CharacterPackQuality {
  status: "source-verified" | "unverified" | "not-generated";
  checklistVersion: 1;
  evidence?: string[];
}

export interface CharacterPackLicense {
  assetLicense: "noassertion";
  usageScope: "personal-custom-only" | "unresolved";
  notice: string;
}

export interface CharacterIdentityCopy {
  characterName: string;
  title: string;
  subtitle: string;
  settingsTitle: string;
  settingsSubtitle: string;
  inputPlaceholder: string;
  thinkingLabel: string;
  cameraAction: string;
  cameraPrompt: string;
  aboutDescription: string;
}

export interface CharacterPackEntry {
  id: string;
  displayName: string;
  status: CharacterPackStatus;
  enabled: boolean;
  identityPreset?: "paimon";
  binding: CharacterPackBinding;
  skinIds?: string[];
  copy?: Partial<CharacterIdentityCopy>;
  quality: CharacterPackQuality;
  license: CharacterPackLicense;
}

export interface CharacterPackCatalog {
  schemaVersion: 1;
  defaultPackId: string;
  themes: CharacterThemeProfile[];
  voiceProfiles: CharacterVoiceProfile[];
  packs: CharacterPackEntry[];
}

export interface ResolvedCharacterPack {
  pack: CharacterPackEntry;
  theme: CharacterThemeProfile;
  voiceProfile: CharacterVoiceProfile;
}
