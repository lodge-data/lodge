import { apiFetch } from "@/api/client";

export interface TourClaim {
  /** True only for the first claim on this account. */
  claimed: boolean;
}

export function claimMyTour(): Promise<TourClaim> {
  return apiFetch<TourClaim>("/users/me/tour/claim", { method: "POST" });
}
