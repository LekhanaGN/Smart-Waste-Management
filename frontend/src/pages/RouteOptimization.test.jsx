import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, test, vi } from 'vitest'
import RouteOptimization from './RouteOptimization'

vi.mock('../components/GISMap', () => ({
  default: ({ routes }) => <div data-testid="gis-map">{routes.map((route) => route.vehicle_id).join(',')}</div>,
}))

vi.mock('../services/api', () => ({
  getRoutes: vi.fn(),
  getBins: vi.fn(),
  optimizeRoutes: vi.fn(),
  startVehicleCollection: vi.fn(),
  collectBin: vi.fn(),
}))

import * as api from '../services/api'

const vehicle = (id, binIds) => ({
  vehicle_id: id,
  vehicle_name: `Collection Vehicle ${id.slice(-1)}`,
  vehicle_status: 'PENDING',
  capacity_litres: 500,
  total_load_litres: 100,
  capacity_utilization_pct: 20,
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
  summary: {
    vehicles_used: 3,
    assigned_bins: 5,
    total_collected_litres: 250,
    total_distance_km: 8,
  },
}

beforeEach(() => {
  vi.clearAllMocks()
  api.getRoutes.mockResolvedValue({ data: routeFixture })
  api.getBins.mockResolvedValue({ data: [] })
  api.optimizeRoutes.mockResolvedValue({ data: routeFixture })
  api.startVehicleCollection.mockResolvedValue({
    data: {
      route: {
        ...routeFixture,
        vehicles: routeFixture.vehicles.map((item, index) => index === 0
          ? { ...item, vehicle_status: 'IN_PROGRESS', stops: item.stops.map((stop, stopIndex) => ({ ...stop, collection_status: stopIndex === 0 ? 'IN_PROGRESS' : 'PENDING' })) }
          : item),
      },
    },
  })
  api.collectBin.mockResolvedValue({
    data: {
      route: {
        ...routeFixture,
        vehicles: routeFixture.vehicles.map((item, index) => index === 0
          ? { ...item, vehicle_status: 'IN_PROGRESS', stops: item.stops.map((stop, stopIndex) => ({ ...stop, collection_status: stopIndex === 0 ? 'COLLECTED' : 'PENDING' })) }
          : item),
      },
    },
  })
  vi.stubGlobal('confirm', vi.fn(() => true))
})

test('renders all three vehicles and route-order stop sequences', async () => {
  render(<RouteOptimization />)

  expect(await screen.findByText('Collection Vehicle 1')).toBeTruthy()
  expect(screen.getByText('Collection Vehicle 2')).toBeTruthy()
  expect(screen.getByText('Collection Vehicle 3')).toBeTruthy()
  expect(screen.getAllByText('500 L').length).toBeGreaterThanOrEqual(1)
  expect(screen.getByTestId('gis-map')).toHaveTextContent('VEH_01,VEH_02,VEH_03')
  expect(screen.getAllByText('PENDING').length).toBeGreaterThanOrEqual(5)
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
  expect(await screen.findByText('BIN_01 marked collected.')).toBeTruthy()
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

test('prevent duplicate action while a workflow request is pending', async () => {
  let resolveStart
  api.startVehicleCollection.mockImplementation(() => new Promise((resolve) => { resolveStart = resolve }))
  render(<RouteOptimization />)

  const startButtons = await screen.findAllByRole('button', { name: 'Start collection' })
  fireEvent.click(startButtons[0])

  await waitFor(() => expect(startButtons[0]).toBeDisabled())
  resolveStart({ data: { route: routeFixture } })
})
