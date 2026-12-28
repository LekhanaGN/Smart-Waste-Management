import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, test, vi } from 'vitest'
import RouteOptimization from './RouteOptimization'

vi.mock('../components/GISMap', () => ({
  default: ({ bins, routes }) => (
    <div data-testid="gis-map">
      bins:{bins.length}|routes:{routes.map((route) => route.vehicle_id).join(',')}
    </div>
  ),
}))

vi.mock('../services/api', () => ({
  extractApiError: (err, fallback = 'Error') => err?.response?.data?.error || err?.message || fallback,
  getRoutes: vi.fn(),
  getBins: vi.fn(),
  getCollectionHistory: vi.fn(),
  getCollectionStatus: vi.fn(),
  optimizeRoutes: vi.fn(),
  startVehicleCollection: vi.fn(),
  collectBin: vi.fn(),
}))

import * as api from '../services/api'

const vehicle = (id, binIds, status = 'PENDING') => ({
  vehicle_id: id,
  vehicle_name: `Collection Vehicle ${id.slice(-1)}`,
  vehicle_status: status,
  capacity_litres: 500,
  total_load_litres: 100,
  capacity_utilization_pct: 20,
  distance_km: 1.2,
  distance_to_last_stop_km: 1.2,
  assigned_bins: binIds,
  stops: binIds.map((binId, index) => ({
    bin_id: binId,
    stop_number: index + 1,
    waste_litres: 50,
    priority: 'WARNING',
    collection_status: 'PENDING',
  })),
})

const routeFixture = {
  status: 'available',
  route_key: 'route-test',
  vehicles: [
    vehicle('VEH_01', ['BIN_01', 'BIN_02']),
    vehicle('VEH_02', ['BIN_03']),
    vehicle('VEH_03', ['BIN_04', 'BIN_05']),
  ],
  progress: {
    total_bins: 5,
    collected_bins: 0,
    in_progress_bins: 0,
    pending_bins: 5,
    completion_percentage: 0,
  },
  summary: {
    available_vehicles: 3,
    vehicles_used: 3,
    selected_bins: 5,
    assigned_bins: 5,
    total_demand_litres: 250,
    total_collected_litres: 250,
    total_distance_km: 8,
    fleet_utilization_pct: 16.7,
  },
}

beforeEach(() => {
  vi.clearAllMocks()
  api.getRoutes.mockResolvedValue({ data: routeFixture })
  api.getBins.mockResolvedValue({ data: [{ id: 'BIN_01', latitude: 12.97, longitude: 77.59 }] })
  api.getCollectionHistory.mockResolvedValue({
    data: {
      count: 0,
      total_collected_waste_litres: 0,
      records: [],
    },
  })
  api.getCollectionStatus.mockResolvedValue({ data: { route: routeFixture } })
  api.optimizeRoutes.mockResolvedValue({
    data: { ...routeFixture, status: 'completed', unassigned_bins: [] },
  })
  api.startVehicleCollection.mockResolvedValue({
    data: {
      vehicle_status: 'IN_PROGRESS',
      route: {
        ...routeFixture,
        vehicles: routeFixture.vehicles.map((item, index) =>
          index === 0
            ? {
                ...item,
                vehicle_status: 'IN_PROGRESS',
                stops: item.stops.map((stop, stopIndex) => ({
                  ...stop,
                  collection_status: stopIndex === 0 ? 'IN_PROGRESS' : 'PENDING',
                })),
              }
            : item,
        ),
      },
    },
  })
  api.collectBin.mockResolvedValue({
    data: {
      collection_status: 'COLLECTED',
      vehicle_status: 'IN_PROGRESS',
      next_stop_bin_id: 'BIN_02',
      current_position: {
        latitude: 12.9716,
        longitude: 77.5946,
        source: 'simulated_stop_tracking',
        is_simulated: true,
        last_collected_bin_id: 'BIN_01',
      },
      route: {
        ...routeFixture,
        vehicles: routeFixture.vehicles.map((item, index) =>
          index === 0
            ? {
                ...item,
                vehicle_status: 'IN_PROGRESS',
                next_stop_bin_id: 'BIN_02',
                remaining_stop_count: 1,
                remaining_distance_km: 0.7,
                current_position: {
                  latitude: 12.9716,
                  longitude: 77.5946,
                  source: 'simulated_stop_tracking',
                  is_simulated: true,
                  last_collected_bin_id: 'BIN_01',
                },
                stops: item.stops.map((stop, stopIndex) => ({
                  ...stop,
                  collection_status: stopIndex === 0 ? 'COLLECTED' : 'IN_PROGRESS',
                  is_next_stop: stopIndex === 1,
                })),
              }
            : item,
        ),
      },
    },
  })
  vi.stubGlobal('confirm', vi.fn(() => true))
})

test('renders all three vehicles, route-order stop sequences, and bins on GIS map', async () => {
  render(<RouteOptimization />)

  expect(await screen.findByText('Collection Vehicle 1')).toBeTruthy()
  expect(screen.getByText('Collection Vehicle 2')).toBeTruthy()
  expect(screen.getByText('Collection Vehicle 3')).toBeTruthy()
  expect(screen.getAllByText('500 L').length).toBeGreaterThanOrEqual(1)
  expect(screen.getByTestId('gis-map')).toHaveTextContent('bins:1|routes:VEH_01,VEH_02,VEH_03')
  expect(screen.getAllByText('PENDING').length).toBeGreaterThanOrEqual(5)
})

test('optimizes routes and fetches persisted backend route_key', async () => {
  render(<RouteOptimization />)
  const optBtn = await screen.findByRole('button', { name: 'Optimize Routes' })
  fireEvent.click(optBtn)

  await waitFor(() => expect(api.optimizeRoutes).toHaveBeenCalledTimes(1))
  expect(await screen.findByText(/Routes optimized and persisted/)).toBeTruthy()
  expect(api.getRoutes).toHaveBeenCalledTimes(2)
})

test('starts VEH_01 and marks the first bin collected', async () => {
  render(<RouteOptimization />)
  const startButtons = await screen.findAllByRole('button', { name: 'Start collection' })
  fireEvent.click(startButtons[0])

  await waitFor(() => expect(api.startVehicleCollection).toHaveBeenCalledWith('route-test', 'VEH_01'))
  expect(await screen.findByText('Collection started for VEH_01.')).toBeTruthy()

  const markButtons = await screen.findAllByRole('button', { name: 'Mark collected' })
  fireEvent.click(markButtons[0])

  await waitFor(() => expect(api.collectBin).toHaveBeenCalledWith('route-test', 'VEH_01', 'BIN_01'))
  expect(
    await screen.findByText('BIN_01 marked collected (fill reset to 0%). Vehicle moved to BIN_01; next stop: BIN_02.'),
  ).toBeTruthy()
  expect(screen.getByText('Simulated tracking · at BIN_01')).toBeTruthy()
  expect(api.getBins).toHaveBeenCalledTimes(2)
  expect(api.getCollectionHistory).toHaveBeenCalledTimes(2)
})

test('handles 409 duplicate collection conflict and refreshes live workflow', async () => {
  render(<RouteOptimization />)
  const startButtons = await screen.findAllByRole('button', { name: 'Start collection' })
  fireEvent.click(startButtons[0])
  await screen.findByText('Collection started for VEH_01.')

  api.collectBin.mockRejectedValueOnce({
    response: {
      status: 409,
      data: { error: "Bin 'BIN_01' has already been collected by vehicle 'VEH_01'." },
    },
  })

  const markButtons = await screen.findAllByRole('button', { name: 'Mark collected' })
  fireEvent.click(markButtons[0])

  expect(
    await screen.findByText("Bin 'BIN_01' has already been collected by vehicle 'VEH_01'."),
  ).toBeTruthy()
  await waitFor(() => expect(api.getCollectionStatus).toHaveBeenCalledWith('route-test'))
})

test('shows backend unavailable error without updating workflow state', async () => {
  api.startVehicleCollection.mockRejectedValue({
    response: { data: { error: 'Collection workflow persistence is unavailable.' } },
  })
  render(<RouteOptimization />)

  const startButtons = await screen.findAllByRole('button', { name: 'Start collection' })
  fireEvent.click(startButtons[0])

  expect(await screen.findByText('Unable to load data')).toBeTruthy()
  expect(screen.getByText('Collection workflow persistence is unavailable.')).toBeTruthy()
})

test('prevents duplicate action while a workflow request is pending', async () => {
  let resolveStart
  api.startVehicleCollection.mockImplementation(() => new Promise((resolve) => { resolveStart = resolve }))
  render(<RouteOptimization />)

  const startButtons = await screen.findAllByRole('button', { name: 'Start collection' })
  fireEvent.click(startButtons[0])

  await waitFor(() => expect(startButtons[0]).toBeDisabled())
  expect(startButtons[1]).toBeDisabled()
  resolveStart({ data: { route: routeFixture } })
})
