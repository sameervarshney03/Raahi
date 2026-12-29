type Candidate = {
  confirmed: boolean;
  fit_status: string;
  suggested_window_ist: string;
  current_prob: number;
  suggested_prob: number;
};

export function preventionAction(row: Candidate) {
  if (row.confirmed) return "Confirmed";
  if (row.fit_status !== "fits_route" || !(row.suggested_prob < row.current_prob) ||
      !parseWindow(row.suggested_window_ist)) return "Manual review";
  return "Confirm availability";
}

export function parseWindow(value: string) {
  const parts = value.split(/\s*[-–]\s*/);
  if (parts.length !== 2 || !parts.every(time => /^(?:[01]\d|2[0-3]):[0-5]\d$/.test(time))
      || parts[0] >= parts[1]) return null;
  return parts;
}

export function windowError(start: string, end: string, promised: string) {
  const bounds = parseWindow(promised);
  if (!bounds) return "The promised window is unavailable. Refresh the plan.";
  if (!parseWindow(start + "-" + end)) return "Enter a valid start and later end in HH:MM.";
  if (start >= bounds[1] || end <= bounds[0]) return "Choose a time overlapping the promised window.";
  return "";
}
