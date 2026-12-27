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

export function getSimulatedVehicleLocation(vehicleId) {
  return SIMULATED_VEHICLE_LOCATIONS[vehicleId] || {
    latitude: SIMULATED_DEPOT.latitude,
    longitude: SIMULATED_DEPOT.longitude,
  }
}
