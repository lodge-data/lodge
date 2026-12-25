export class LodgeRealtimeClient {
  constructor({ apiBaseUrl, serviceToken = "", fetchImpl = globalThis.fetch }) {
    if (!fetchImpl) {
      throw new Error("fetch is required");
    }
    this.apiBaseUrl = apiBaseUrl;
    this.serviceToken = serviceToken;
    this.fetchImpl = fetchImpl;
  }

  async authenticate(token) {
    return this.post("/api/internal/realtime/authenticate", { token });
  }

  async loadDocument(collabDocumentId, token) {
    return this.post(
      `/api/internal/realtime/documents/${collabDocumentId}/load`,
      {
        token,
      },
    );
  }

  async storeDocument(collabDocumentId, body) {
    return this.post(
      `/api/internal/realtime/documents/${collabDocumentId}/store`,
      body,
    );
  }

  async auditDocumentEvent(collabDocumentId, body) {
    return this.post(
      `/api/internal/realtime/documents/${collabDocumentId}/audit`,
      body,
    );
  }

  async meterResource(body) {
    return this.post("/api/internal/realtime/resources", body);
  }

  async post(path, body) {
    const response = await this.fetchImpl(`${this.apiBaseUrl}${path}`, {
      method: "POST",
      headers: {
        "content-type": "application/json",
        ...(this.serviceToken
          ? { "X-Lodge-Realtime-Token": this.serviceToken }
          : {}),
      },
      body: JSON.stringify(body),
    });
    const text = await response.text();
    const payload = text ? JSON.parse(text) : {};
    if (!response.ok) {
      const detail =
        typeof payload.detail === "string"
          ? payload.detail
          : response.statusText;
      const error = new Error(
        detail || `Lodge API request failed with ${response.status}`,
      );
      error.status = response.status;
      throw error;
    }
    return payload;
  }
}
