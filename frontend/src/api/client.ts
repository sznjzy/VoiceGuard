import { parsePrometheusMetrics } from "./metricsParser";
import type {
  ApiErrorBody,
  CallDetail,
  HealthReady,
  PaginatedCalls,
  PaginatedFindings,
  ParsedMetrics,
  ReviewCreateRequest,
  ReviewCreateResponse,
  Statistics,
} from "./types";

export class ApiClientError extends Error {
  status: number;
  errorCode: string;

  constructor(status: number, message: string, errorCode = "API_ERROR") {
    super(message);
    this.status = status;
    this.errorCode = errorCode;
  }
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
  });

  if (!res.ok) {
    let body: ApiErrorBody = {};
    try {
      body = (await res.json()) as ApiErrorBody;
    } catch {
      // Non-JSON error body
    }
    throw new ApiClientError(
      res.status,
      body.message || `Request failed with status ${res.status}`,
      body.error_code || "HTTP_ERROR"
    );
  }
  return (await res.json()) as T;
}

export interface CallsFilterParams {
  limit?: number;
  offset?: number;
  agent_id?: string;
  processing_status?: string;
  safety_outcome?: string;
  review_status?: string;
  date_from?: string;
  date_to?: string;
}

function buildQuery(params: Record<string, string | number | undefined>): string {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== "") {
      sp.set(k, String(v));
    }
  }
  const qs = sp.toString();
  return qs ? `?${qs}` : "";
}

const REVIEW_API_KEY = (
  import.meta as ImportMeta & { env?: Record<string, string | undefined> }
).env?.VITE_REVIEW_API_KEY?.trim();

function reviewAuthHeaders(): Record<string, string> {
  return REVIEW_API_KEY ? { "X-API-Key": REVIEW_API_KEY } : {};
}

export const apiClient = {
  getStatistics(): Promise<Statistics> {
    return requestJson<Statistics>("/api/v1/statistics");
  },

  listCalls(params: CallsFilterParams = {}): Promise<PaginatedCalls> {
    return requestJson<PaginatedCalls>(`/api/v1/calls${buildQuery({ ...params })}`);
  },

  listPendingReviews(params: CallsFilterParams = {}): Promise<PaginatedCalls> {
    return requestJson<PaginatedCalls>(`/api/v1/reviews/pending${buildQuery({ ...params })}`, {
      headers: reviewAuthHeaders(),
    });
  },

  getCallDetail(callId: string): Promise<CallDetail> {
    return requestJson<CallDetail>(`/api/v1/calls/${encodeURIComponent(callId)}`);
  },

  listFindings(params: {
    limit?: number;
    offset?: number;
    policy_id?: string;
    severity?: string;
    agent_id?: string;
  } = {}): Promise<PaginatedFindings> {
    return requestJson<PaginatedFindings>(`/api/v1/findings${buildQuery({ ...params })}`);
  },

  submitReview(callId: string, body: ReviewCreateRequest): Promise<ReviewCreateResponse> {
    return requestJson<ReviewCreateResponse>(
      `/api/v1/calls/${encodeURIComponent(callId)}/reviews`,
      {
        method: "POST",
        headers: reviewAuthHeaders(),
        body: JSON.stringify(body),
      }
    );
  },

  async getHealthReady(): Promise<HealthReady> {
    const res = await fetch("/health/ready");
    const data = (await res.json()) as HealthReady;
    return data;
  },

  async getMetrics(): Promise<ParsedMetrics> {
    const res = await fetch("/metrics");
    if (!res.ok) {
      throw new ApiClientError(res.status, "Failed to fetch Prometheus metrics");
    }
    const text = await res.text();
    return parsePrometheusMetrics(text);
  },
};
