import { LifecycleStages, LogLevel, Univer, mergeLocales } from "@univerjs/core";
import { FUniver } from "@univerjs/core/lib/facade";
import { defaultTheme } from "@univerjs/themes";

export { LifecycleStages, defaultTheme, mergeLocales };

type PluginEntry = [new (...args: never[]) => unknown, unknown] | (new (...args: never[]) => unknown);

interface UniverPreset {
  plugins?: PluginEntry[];
}

interface CreateUniverOptions {
  locale?: unknown;
  locales?: Record<string, unknown>;
  theme?: unknown;
  presets?: Array<UniverPreset | [UniverPreset, ...unknown[]]>;
  plugins?: PluginEntry[];
  override?: unknown[];
  [key: string]: unknown;
}

export function createUniver(options: CreateUniverOptions): {
  univer: Univer;
  univerAPI: ReturnType<typeof FUniver.newAPI>;
} {
  const { presets = [], plugins = [], override = [], ...rest } = options;
  const univer = new Univer({
    logLevel: LogLevel.WARN,
    ...rest,
    override,
  } as ConstructorParameters<typeof Univer>[0]);

  const registered = new Map<string, { plugin: unknown; options?: unknown }>();
  for (const entry of presets) {
    const preset = Array.isArray(entry) ? entry[0] : entry;
    for (const item of preset.plugins ?? []) {
      const [plugin, pluginOptions] = Array.isArray(item) ? [item[0], item[1]] : [item];
      const name = (plugin as { pluginName?: string }).pluginName ?? String(registered.size);
      if (registered.has(name)) registered.delete(name);
      registered.set(name, { plugin, options: pluginOptions });
    }
  }
  for (const item of plugins) {
    const [plugin, pluginOptions] = Array.isArray(item) ? [item[0], item[1]] : [item];
    const name = (plugin as { pluginName?: string }).pluginName ?? String(registered.size);
    registered.set(name, { plugin, options: pluginOptions });
  }
  for (const { plugin, options: pluginOptions } of registered.values()) {
    univer.registerPlugin(plugin as never, pluginOptions as never);
  }
  return {
    univer,
    univerAPI: FUniver.newAPI(univer),
  };
}
