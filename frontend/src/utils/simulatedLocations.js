export const SIMULATED_DEPOT = Object.freeze({
  id: 'DEPOT_BLR_01',
  name: 'Simulated Bengaluru Depot',
  latitude: 12.9716,
  longitude: 77.5946,
})

export const SIMULATED_VEHICLE_LOCATIONS = Object.freeze({
  VEH_01: Object.freeze({ latitude: 12.9688, longitude: 77.5912 }),
  VEH_02: Object.freeze({ latitude: 12.9744, longitude: 77.5978 }),
  VEH_03: Object.freeze({ latitude: 12.9751, longitude: 77.5917 }),
})

function isValidNumber(value) {
  return value !== null && value !== undefined && value !== '' && Number.isFinite(Number(value))
}

export function getSimulatedVehicleLocation(vehicleId) {
  return SIMULATED_VEHICLE_LOCATIONS[vehicleId] || {
    latitude: SIMULATED_DEPOT.latitude,
    longitude: SIMULATED_DEPOT.longitude,
  }
}

/**
 * Resolve the latest known vehicle position without falling back to the
 * original starting coordinates once stops have been collected.
 * Always marks positions as simulated (never real GPS).
 */
export function resolveVehiclePosition(route) {
  const current = route?.current_position
  if (current && isValidNumber(current.latitude) && isValidNumber(current.longitude)) {
    return {
      latitude: Number(current.latitude),
      longitude: Number(current.longitude),
      source: current.source || 'simulated_stop_tracking',
      is_simulated: current.is_simulated !== false,
      last_collected_bin_id: current.last_collected_bin_id || null,
      updated_at: current.updated_at || null,
    }
  }

  // Fallback: derive from the most recently collected stop on this route
  const collectedStops = (route?.stops || [])
    .filter(
      (stop) =>
        String(stop?.collection_status || '').toUpperCase() === 'COLLECTED' &&
        isValidNumber(stop?.latitude) &&
        isValidNumber(stop?.longitude),
    )
    .sort((a, b) => {
      const ta = String(a?.collected_at || '')
      const tb = String(b?.collected_at || '')
      if (ta !== tb) return ta.localeCompare(tb)
      return Number(a?.stop_number || 0) - Number(b?.stop_number || 0)
    })

  if (collectedStops.length > 0) {
    const latest = collectedStops[collectedStops.length - 1]
    return {
      latitude: Number(latest.latitude),
      longitude: Number(latest.longitude),
      source: 'simulated_stop_tracking',
      is_simulated: true,
      last_collected_bin_id: latest.bin_id || null,
      updated_at: latest.collected_at || latest.updated_at || null,
    }
  }

  const start = route?.starting_position
  if (start && isValidNumber(start.latitude) && isValidNumber(start.longitude)) {
    return {
      latitude: Number(start.latitude),
      longitude: Number(start.longitude),
      source: start.source || 'simulated_start',
      is_simulated: true,
      last_collected_bin_id: null,
      updated_at: null,
    }
  }

  const fallback = getSimulatedVehicleLocation(route?.vehicle_id)
  return {
    latitude: Number(fallback.latitude),
    longitude: Number(fallback.longitude),
    source: 'simulated_start',
    is_simulated: true,
    last_collected_bin_id: null,
    updated_at: null,
  }
}

export function formatVehiclePositionLabel(position) {
  if (!position) return 'Simulated start'
  if (position.last_collected_bin_id) {
    return `Simulated tracking · at ${position.last_collected_bin_id}`
  }
  return 'Simulated start (not real GPS)'
}
