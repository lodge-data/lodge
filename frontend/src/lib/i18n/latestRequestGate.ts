/** Applies only the newest async preference response.
 *
 * Locale reads begin at authentication boundaries while locale writes begin
 * from an explicit user selection. A slower, older read must never overwrite
 * a newer selection after it resolves.
 */
export class LatestRequestGate {
  private version = 0;

  invalidate(): void {
    this.version += 1;
  }

  async run<T>(
    request: () => Promise<T>,
    apply: (result: T) => void,
    reject?: (error: unknown) => void,
  ): Promise<T> {
    const version = ++this.version;
    try {
      const result = await request();
      if (version === this.version) apply(result);
      return result;
    } catch (error) {
      if (version === this.version) reject?.(error);
      throw error;
    }
  }
}
