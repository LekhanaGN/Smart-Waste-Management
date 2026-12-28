-- Optional Phase 8 SQL migration: dedicated vehicle position columns.
-- NOTE: NOT required for the current implementation, because the backend already
-- persists current_position, starting_position, and position_history inside the
-- existing `collection_routes.route_data` JSONB column (zero schema change needed).
-- Run this only if you later want dedicated last-known position columns on `vehicles`.

ALTER TABLE public.vehicles
  ADD COLUMN IF NOT EXISTS current_latitude DOUBLE PRECISION,
  ADD COLUMN IF NOT EXISTS current_longitude DOUBLE PRECISION,
  ADD COLUMN IF NOT EXISTS position_source TEXT DEFAULT 'simulated_start',
  ADD COLUMN IF NOT EXISTS last_collected_bin_id TEXT REFERENCES public.bins(id),
  ADD COLUMN IF NOT EXISTS position_updated_at TIMESTAMPTZ;

COMMENT ON COLUMN public.vehicles.position_source IS
  'Tracking source identifier (e.g. simulated_start, simulated_stop_tracking). Never label simulated positions as real GPS.';
