import type { AppIdeSession } from "./types";

export interface ActiveAppIdeSession {
  workspaceId: string;
  session: AppIdeSession;
}

export function saveActiveAppIdeSession<T>(
  active: ActiveAppIdeSession,
  save: (workspaceId: string, sessionId: string) => Promise<T>,
): Promise<T> {
  return save(active.workspaceId, active.session.id);
}

export class AppIdeSessionCoordinator {
  private active: ActiveAppIdeSession | null = null;
  private chain: Promise<void> = Promise.resolve();
  private readonly close: (workspaceId: string, sessionId: string) => Promise<void>;
  private readonly create: (workspaceId: string) => Promise<AppIdeSession>;
  private generation = 0;
  private stopped = false;

  constructor(
    create: (workspaceId: string) => Promise<AppIdeSession>,
    close: (workspaceId: string, sessionId: string) => Promise<void>,
  ) {
    this.create = create;
    this.close = close;
  }

  replace(workspaceId: string): Promise<ActiveAppIdeSession | null> {
    this.stopped = false;
    const generation = ++this.generation;
    return this.enqueue(async () => {
      await this.closeActive();
      if (this.stopped || generation !== this.generation) return null;
      const session = await this.create(workspaceId);
      if (this.stopped || generation !== this.generation) {
        await this.close(workspaceId, session.id).catch(() => undefined);
        return null;
      }
      this.active = { workspaceId, session };
      return this.active;
    });
  }

  stop(): Promise<void> {
    this.stopped = true;
    this.generation += 1;
    return this.enqueue(async () => {
      await this.closeActive();
      return null;
    }).then(() => undefined);
  }

  private async closeActive(): Promise<void> {
    const active = this.active;
    this.active = null;
    if (!active) return;
    await this.close(active.workspaceId, active.session.id).catch(() => undefined);
  }

  private enqueue<T>(operation: () => Promise<T>): Promise<T> {
    const result = this.chain.then(operation, operation);
    this.chain = result.then(
      () => undefined,
      () => undefined,
    );
    return result;
  }
}
