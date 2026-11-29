import { useCallback, useEffect, useRef, useState } from "react";
import { Badge, Button, Code, Group, Loader, Stack, Text } from "@mantine/core";
import type { HermesDevice } from "../services/hermes/client";

export interface DeviceSettingsProps {
  gatewayContextKey?: string;
  listDevices?: (gatewayContextKey?: string) => Promise<HermesDevice[]>;
  revokeDevice?: (
    deviceId: number,
    deletePrivateData: boolean,
    gatewayContextKey?: string,
  ) => Promise<void>;
  rotatePairingCode?: (gatewayContextKey?: string) => Promise<string>;
}

interface GatewayContext {
  key: string | undefined;
  generation: number;
}

interface ContextValue<T> {
  context: GatewayContext;
  value: T;
}

function formatLastSeen(timestamp: number): string {
  if (!Number.isFinite(timestamp) || timestamp <= 0) return "未知";
  return new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  }).format(new Date(timestamp * 1_000));
}

export function DeviceSettings({
  gatewayContextKey,
  listDevices,
  revokeDevice,
  rotatePairingCode,
}: DeviceSettingsProps) {
  const contextRef = useRef<GatewayContext>({ key: gatewayContextKey, generation: 0 });
  if (contextRef.current.key !== gatewayContextKey) {
    contextRef.current = {
      key: gatewayContextKey,
      generation: contextRef.current.generation + 1,
    };
  }
  const currentContext = contextRef.current;
  const requestGenerationRef = useRef(0);
  const [deviceState, setDeviceState] = useState<ContextValue<HermesDevice[]> | null>(null);
  const [loadingContext, setLoadingContext] = useState<GatewayContext | null>(null);
  const [busyState, setBusyState] = useState<ContextValue<number> | null>(null);
  const [confirmState, setConfirmState] = useState<ContextValue<number> | null>(null);
  const [errorState, setErrorState] = useState<ContextValue<string> | null>(null);
  const [signedOutContext, setSignedOutContext] = useState<GatewayContext | null>(null);
  const [rotateConfirmContext, setRotateConfirmContext] = useState<GatewayContext | null>(null);
  const [rotationBusyContext, setRotationBusyContext] = useState<GatewayContext | null>(null);
  const [rotatedCodeState, setRotatedCodeState] = useState<ContextValue<string> | null>(null);

  const devices = deviceState?.context === currentContext ? deviceState.value : [];
  const loading = loadingContext === currentContext;
  const busyDeviceId = busyState?.context === currentContext ? busyState.value : null;
  const confirmDeviceId = confirmState?.context === currentContext ? confirmState.value : null;
  const error = errorState?.context === currentContext ? errorState.value : "";
  const signedOut = signedOutContext === currentContext;
  const rotateConfirming = rotateConfirmContext === currentContext;
  const rotationBusy = rotationBusyContext === currentContext;
  const rotatedCode = rotatedCodeState?.context === currentContext
    ? rotatedCodeState.value
    : "";

  const load = useCallback(async () => {
    if (!listDevices) return;
    const requestContext = currentContext;
    const requestGeneration = ++requestGenerationRef.current;
    setLoadingContext(requestContext);
    setErrorState(null);
    try {
      const nextDevices = requestContext.key === undefined
        ? await listDevices()
        : await listDevices(requestContext.key);
      if (
        contextRef.current !== requestContext
        || requestGenerationRef.current !== requestGeneration
      ) return;
      setDeviceState({ context: requestContext, value: nextDevices });
    } catch (reason) {
      if (
        contextRef.current === requestContext
        && requestGenerationRef.current === requestGeneration
      ) {
        setErrorState({ context: requestContext, value: String(reason) });
      }
    } finally {
      if (
        contextRef.current === requestContext
        && requestGenerationRef.current === requestGeneration
      ) {
        setLoadingContext(null);
      }
    }
  }, [currentContext, listDevices]);

  useEffect(() => {
    void load();
  }, [load]);

  const revoke = async (
    device: HermesDevice,
    deletePrivateData: boolean,
    deviceContext: GatewayContext,
  ) => {
    if (!revokeDevice || busyDeviceId !== null) return;
    if (contextRef.current !== deviceContext) return;
    setBusyState({ context: deviceContext, value: device.id });
    setErrorState(null);
    try {
      if (deviceContext.key === undefined) {
        await revokeDevice(device.id, deletePrivateData);
      } else {
        await revokeDevice(device.id, deletePrivateData, deviceContext.key);
      }
      if (contextRef.current !== deviceContext) return;
      setConfirmState(null);
      if (device.is_current) {
        setDeviceState({ context: deviceContext, value: [] });
        setSignedOutContext(deviceContext);
      } else {
        setDeviceState((current) => ({
          context: deviceContext,
          value: current?.context === deviceContext
            ? current.value.filter((item) => item.id !== device.id)
            : [],
        }));
        await load();
      }
    } catch (reason) {
      if (contextRef.current === deviceContext) {
        setErrorState({ context: deviceContext, value: String(reason) });
      }
    } finally {
      if (contextRef.current === deviceContext) setBusyState(null);
    }
  };

  const rotateCode = async (rotationContext: GatewayContext) => {
    if (!rotatePairingCode || rotationBusy) return;
    if (contextRef.current !== rotationContext) return;
    setRotationBusyContext(rotationContext);
    setErrorState(null);
    try {
      const code = rotationContext.key === undefined
        ? await rotatePairingCode()
        : await rotatePairingCode(rotationContext.key);
      if (contextRef.current !== rotationContext) return;
      setRotatedCodeState({ context: rotationContext, value: code });
      setRotateConfirmContext(null);
    } catch (reason) {
      if (contextRef.current === rotationContext) {
        setErrorState({ context: rotationContext, value: String(reason) });
      }
    } finally {
      if (contextRef.current === rotationContext) setRotationBusyContext(null);
    }
  };

  const copyRotatedCode = async () => {
    if (!rotatedCode || !navigator.clipboard?.writeText) {
      setErrorState({ context: currentContext, value: "当前环境无法复制，请手动选择配对码。" });
      return;
    }
    try {
      await navigator.clipboard.writeText(rotatedCode);
    } catch (reason) {
      setErrorState({ context: currentContext, value: `复制失败：${String(reason)}` });
    }
  };

  if (signedOut) {
    return (
      <div className="settings-callout" role="status">
        <span aria-hidden="true">✦</span>
        <span>此设备已注销，请重新配对。</span>
      </div>
    );
  }

  return (
    <Stack gap="md">
      <Text size="sm" fw={600} className="settings-section-title">已配对设备</Text>
      <Text size="xs" c="dimmed">
        注销会撤销该设备的访问权限；只有选择删除私密数据时，才会同时删除该设备在 Gateway 保存的私密会话。
      </Text>

      {rotatePairingCode && (
        <div className="settings-device-card">
          <Text size="sm" fw={700}>新设备配对码</Text>
          <Text size="xs" c="dimmed" mt={4}>
            轮换后旧配对码立即失效，已经配对的设备不会自动注销。
          </Text>
          {!rotateConfirming ? (
            <Button
              size="xs"
              variant="light"
              mt="sm"
              disabled={rotationBusy}
              onClick={() => setRotateConfirmContext(currentContext)}
            >
              轮换配对码
            </Button>
          ) : (
            <div className="settings-device-confirm" role="alertdialog" aria-label="确认轮换配对码">
              <Text size="xs">旧配对码会立即失效。确认生成新的配对码吗？</Text>
              <Group gap="xs" mt="xs">
                <Button
                  size="xs"
                  color="red"
                  loading={rotationBusy}
                  onClick={() => { void rotateCode(currentContext); }}
                >
                  确认轮换配对码
                </Button>
                <Button
                  size="xs"
                  variant="default"
                  disabled={rotationBusy}
                  onClick={() => setRotateConfirmContext(null)}
                >
                  取消
                </Button>
              </Group>
            </div>
          )}
          {rotatedCode && (
            <Stack gap="xs" mt="sm">
              <Text size="xs">新配对码只显示到本页关闭，请立即保存：</Text>
              <Code>{rotatedCode}</Code>
              <Button size="xs" variant="default" onClick={() => { void copyRotatedCode(); }}>
                复制新配对码
              </Button>
            </Stack>
          )}
        </div>
      )}

      {!listDevices || !revokeDevice ? (
        <Text size="sm" c="dimmed">连接 Hermes 后可管理已配对设备。</Text>
      ) : loading && devices.length === 0 ? (
        <Group gap="xs"><Loader size="xs" /><Text size="sm">正在读取设备…</Text></Group>
      ) : devices.length === 0 && !error ? (
        <Text size="sm" c="dimmed">没有可管理的已配对设备。</Text>
      ) : (
        <Stack gap="sm">
          {devices.map((device) => (
            <div className="settings-device-card" key={device.id}>
              <Group justify="space-between" align="flex-start" gap="sm" wrap="nowrap">
                <div>
                  <Group gap="xs">
                    <Text size="sm" fw={700}>{device.name}</Text>
                    {device.is_current && <Badge size="xs" variant="light">当前设备</Badge>}
                  </Group>
                  <Text size="xs" c="dimmed" mt={4}>
                    最近使用：{formatLastSeen(device.last_seen_at)}
                  </Text>
                </div>
              </Group>

              <Group gap="xs" mt="sm">
                <Button
                  size="xs"
                  variant="light"
                  disabled={busyDeviceId !== null}
                  loading={busyDeviceId === device.id && confirmDeviceId === null}
                  aria-label={`注销${device.name}`}
                  onClick={() => { void revoke(device, false, currentContext); }}
                >
                  注销
                </Button>
                <Button
                  size="xs"
                  variant="subtle"
                  color="red"
                  disabled={busyDeviceId !== null}
                  aria-label={`注销并删除${device.name}的私密数据`}
                  onClick={() => setConfirmState({ context: currentContext, value: device.id })}
                >
                  注销并删除私密数据
                </Button>
              </Group>

              {confirmDeviceId === device.id && (
                <div className="settings-device-confirm" role="alertdialog" aria-label={`确认删除${device.name}的私密数据`}>
                  <Text size="xs">
                    该设备的私密会话将被永久删除且不可恢复。确认继续吗？
                  </Text>
                  <Group gap="xs" mt="xs">
                    <Button
                      size="xs"
                      color="red"
                      loading={busyDeviceId === device.id}
                      onClick={() => { void revoke(device, true, currentContext); }}
                    >
                      确认注销并删除
                    </Button>
                    <Button
                      size="xs"
                      variant="default"
                      disabled={busyDeviceId !== null}
                      onClick={() => setConfirmState(null)}
                    >
                      取消
                    </Button>
                  </Group>
                </div>
              )}
            </div>
          ))}
        </Stack>
      )}

      {error && <Text size="xs" c="red" role="alert">{error}</Text>}
    </Stack>
  );
}
