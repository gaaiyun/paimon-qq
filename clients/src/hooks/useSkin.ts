import { useEffect, useState } from "react";
import { loadSkinManifest } from "../services/skinService";
import type { SkinManifest } from "../types/skin";

export function useSkin(skinId: string) {
  const [result, setResult] = useState<{
    skinId: string;
    skin: SkinManifest | null;
    error: string | null;
  }>({ skinId, skin: null, error: null });

  useEffect(() => {
    let cancelled = false;
    void loadSkinManifest(skinId)
      .then((manifest) => {
        if (!cancelled) setResult({ skinId, skin: manifest, error: null });
      })
      .catch((reason) => {
        if (!cancelled) setResult({ skinId, skin: null, error: String(reason) });
      });
    return () => {
      cancelled = true;
    };
  }, [skinId]);

  return result.skinId === skinId
    ? { skin: result.skin, error: result.error }
    : { skin: null, error: null };
}
