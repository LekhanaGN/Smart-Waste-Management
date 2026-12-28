import { render, screen } from '@testing-library/react'
import { expect, test, vi } from 'vitest'
import GISMap from './GISMap'

const fitBoundsMock = vi.fn()
const setViewMock = vi.fn()

vi.mock('react-leaflet', () => ({
  MapContainer: ({ children }) => <div data-testid="map-container">{children}</div>,
  TileLayer: () => null,
  Marker: ({ children, position }) => (
    <div data-testid="map-marker" data-pos={position.join(',')}>
      {children}
    </div>
  ),
  Polyline: ({ positions }) => (
    <div
      data-testid="map-polyline"
      data-count={positions.length}
      data-positions={positions.map((p) => p.join(',')).join('|')}
    />
  ),
  Popup: ({ children }) => <div>{children}</div>,
  Tooltip: ({ children }) => <div>{children}</div>,
  useMap: () => ({ setView: setViewMock, fitBounds: fitBoundsMock }),
}))

vi.mock('leaflet', () => ({
  default: {
    divIcon: (opts) => opts,
  },
}))

test('deduplicates bin markers, skips missing GPS, moves vehicle to collected bin, and excludes collected stops from active polyline', () => {
  const bins = [
    { id: 'BIN_01', location_name: 'Zone 1', latitude: 12.9716, longitude: 77.5946, current_fill: 0, priority: 'NORMAL', capacity_litres: 100, waste_volume_litres: 0 },
    // Duplicate BIN_01 should be deduplicated
    { id: 'BIN_01', location_name: 'Zone 1 dup', latitude: 12.9716, longitude: 77.5946, current_fill: 0, priority: 'NORMAL' },
    // Missing/null GPS coordinates must be safely skipped
    { id: 'BIN_NO_GPS', location_name: 'Unknown', latitude: null, longitude: null, current_fill: 40, priority: 'NORMAL' },
    { id: 'BIN_02', location_name: 'Zone 2', latitude: 12.975, longitude: 77.6, current_fill: 70, priority: 'WARNING', capacity_litres: 150, waste_volume_litres: 105 },
  ]
  const routes = [
    {
      vehicle_id: 'VEH_01',
      vehicle_name: 'Collection Vehicle 1',
      vehicle_status: 'IN_PROGRESS',
      current_position: {
        latitude: 12.9716,
        longitude: 77.5946,
        source: 'simulated_stop_tracking',
        is_simulated: true,
        last_collected_bin_id: 'BIN_01',
      },
      next_stop_bin_id: 'BIN_02',
      remaining_distance_km: 0.7,
      total_load_litres: 190,
      capacity_utilization_pct: 38,
      stops: [
        { bin_id: 'BIN_01', stop_number: 1, latitude: 12.9716, longitude: 77.5946, collection_status: 'COLLECTED' },
        { bin_id: 'BIN_02', stop_number: 2, latitude: 12.975, longitude: 77.6, collection_status: 'IN_PROGRESS', is_next_stop: true },
      ],
    },
  ]

  render(<GISMap bins={bins} routes={routes} routeKey="route-dyn-1" />)

  // Markers: 1 depot + 2 valid unique bins + 1 vehicle = 4 (BIN_NO_GPS & duplicate BIN_01 skipped)
  const markers = screen.getAllByTestId('map-marker')
  expect(markers).toHaveLength(4)
  expect(screen.queryByText('BIN_NO_GPS')).toBeNull()

  // Vehicle marker is at BIN_01 (12.9716,77.5946), NOT original simulated start (12.9688,77.5912)
  const vehicleMarker = markers[markers.length - 1]
  expect(vehicleMarker).toHaveAttribute('data-pos', '12.9716,77.5946')

  // Active polyline starts at vehicle's CURRENT position (BIN_01) and goes ONLY to BIN_02 (2 points)
  const polyline = screen.getByTestId('map-polyline')
  expect(polyline).toHaveAttribute('data-count', '2')
  expect(polyline).toHaveAttribute('data-positions', '12.9716,77.5946|12.975,77.6')

  expect(screen.getByText(/Assigned: VEH_01 \(Stop #1\) · COLLECTED/)).toBeTruthy()
  expect(screen.getByText(/Assigned: VEH_01 \(Stop #2\) · IN PROGRESS · NEXT STOP/)).toBeTruthy()
  expect(screen.getAllByText(/Simulated tracking · at BIN_01/).length).toBeGreaterThanOrEqual(1)
})

test('hides active route polyline for completed vehicle and avoids re-fitting bounds on same routeKey', () => {
  fitBoundsMock.mockClear()
  const bins = [
    { id: 'BIN_01', location_name: 'Zone 1', latitude: 12.9716, longitude: 77.5946, current_fill: 85, priority: 'CRITICAL' },
    { id: 'BIN_02', location_name: 'Zone 2', latitude: 12.975, longitude: 77.6, current_fill: 70, priority: 'WARNING' },
  ]
  const activeRoutes = [
    {
      vehicle_id: 'VEH_01',
      vehicle_name: 'Collection Vehicle 1',
      vehicle_status: 'IN_PROGRESS',
      current_position: { latitude: 12.9716, longitude: 77.5946, last_collected_bin_id: 'BIN_01' },
      stops: [
        { bin_id: 'BIN_01', stop_number: 1, latitude: 12.9716, longitude: 77.5946, collection_status: 'COLLECTED' },
        { bin_id: 'BIN_02', stop_number: 2, latitude: 12.975, longitude: 77.6, collection_status: 'IN_PROGRESS' },
      ],
    },
  ]

  const { rerender } = render(<GISMap bins={bins} routes={activeRoutes} routeKey="route-keep-bounds" />)
  expect(fitBoundsMock).toHaveBeenCalledTimes(1)
  expect(screen.getByTestId('map-polyline')).toBeTruthy()

  // Complete BIN_02 on the SAME routeKey -> polyline disappears, map does NOT re-fit bounds
  const completedRoutes = [
    {
      vehicle_id: 'VEH_01',
      vehicle_name: 'Collection Vehicle 1',
      vehicle_status: 'COLLECTED',
      current_position: { latitude: 12.975, longitude: 77.6, last_collected_bin_id: 'BIN_02' },
      stops: [
        { bin_id: 'BIN_01', stop_number: 1, latitude: 12.9716, longitude: 77.5946, collection_status: 'COLLECTED' },
        { bin_id: 'BIN_02', stop_number: 2, latitude: 12.975, longitude: 77.6, collection_status: 'COLLECTED' },
      ],
    },
  ]

  rerender(<GISMap bins={bins} routes={completedRoutes} routeKey="route-keep-bounds" />)
  expect(screen.queryByTestId('map-polyline')).toBeNull()
  expect(fitBoundsMock).toHaveBeenCalledTimes(1)
  // Vehicle remains at last collected bin (BIN_02)
  const markers = screen.getAllByTestId('map-marker')
  expect(markers[markers.length - 1]).toHaveAttribute('data-pos', '12.975,77.6')
})
