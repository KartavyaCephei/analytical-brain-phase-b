import { useLocation } from "react-router";

/** The current address, so tests can check where the app went (pathname + query). */
export function LocationProbe() {
  const location = useLocation();
  return <output data-testid="location" hidden>{`${location.pathname}${location.search}`}</output>;
}
