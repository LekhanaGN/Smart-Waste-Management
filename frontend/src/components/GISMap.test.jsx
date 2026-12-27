import { render, screen } from '@testing-library/react'
import { expect, test, vi } from 'vitest'
import GISMap from './GISMap'

vi.mock('react-leaflet', () => ({
  MapContainer: ({ children }) => <div data-testid="map-container">{children}</div>,
  TileLayer: () => null,
  Marker: ({ children, position }) => (
    <div data-testid="map-marker" data-pos={position.join(',')}>
      {children}
    </div>
  ),
  Polyline: ({ positions }) => (
    <div data-testid="map-polyline" data-count={positions.length} />
  ),
  Popup: ({ children }) => <div>{children}</div>,
  Tooltip: ({ children }) => <div>{children}</div>,
  useMap: () => ({ setView: vi.fn(), fitBounds: vi.fn() }),
}))

vi.mock('leaflet', () => ({
  default: {
    divIcon: (opts) => opts,
  },
}))

test('deduplicates bin markers, skips missing GPS coordinates, and displays collection status', () => {
  const bins = [
    { id: 'BIN_01', location_name: 'Zone 1', latitude: 12.9716, longitude: 77.5946, current_fill: 85, priority: 'CRITICAL', capacity_litres: 100, waste_volume_litres: 85 },
    // Duplicate BIN_01 should be deduplicated
    { id: 'BIN_01', location_name: 'Zone 1 dup', latitude: 12.9716, longitude: 77.5946, current_fill: 85, priority: 'CRITICAL' },
    // Missing/null GPS coordinates must be safely skipped
    { id: 'BIN_NO_GPS', location_name: 'Unknown', latitude: null, longitude: null, current_fill: 40, priority: 'NORMAL' },
    { id: 'BIN_02', location_name: 'Zone 2', latitude: 12.975, longitude: 77.6, current_fill: 70, priority: 'WARNING', capacity_litres: 150, waste_volume_litres: 105 },
  ]
  const routes = [
    {
      vehicle_id: 'VEH_01',
      vehicle_name: 'Collection Vehicle 1',
      vehicle_status: 'IN_PROGRESS',
      total_load_litres: 190,
      capacity_utilization_pct: 38,
      stops: [
        { bin_id: 'BIN_01', stop_number: 1, latitude: 12.9716, longitude: 77.5946, collection_status: 'COLLECTED' },
        { bin_id: 'BIN_02', stop_number: 2, latitude: 12.975, longitude: 77.6, collection_status: 'IN_PROGRESS' },
      ],
    },
  ]

  render(<GISMap bins={bins} routes={routes} />)

  // Markers: 1 depot + 2 valid unique bins + 1 vehicle = 4 (BIN_NO_GPS & duplicate BIN_01 skipped)
  expect(screen.getAllByTestId('map-marker')).toHaveLength(4)
  expect(screen.queryByText('BIN_NO_GPS')).toBeNull()
  expect(screen.getByTestId('map-polyline')).toHaveAttribute('data-count', '3')
  expect(screen.getByText(/Assigned: VEH_01 \(Stop #1\) · COLLECTED/)).toBeTruthy()
  expect(screen.getByText(/Assigned: VEH_01 \(Stop #2\) · IN PROGRESS/)).toBeTruthy()
})
