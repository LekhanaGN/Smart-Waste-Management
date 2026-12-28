import { useEffect, useRef } from 'react'
import { MapContainer, Marker, Polyline, Popup, TileLayer, Tooltip, useMap } from 'react-leaflet'
import L from 'leaflet'
import 'leaflet/dist/leaflet.css'
import {
  formatVehiclePositionLabel,
  resolveVehiclePosition,
  SIMULATED_DEPOT,
} from '../utils/simulatedLocations'

const ROUTE_COLORS = ['#2563eb', '#ef8f24', '#7c3aed', '#0891b2', '#db2777']

function isValidCoord(value) {
  return value !== null && value !== undefined && value !== '' && Number.isFinite(Number(value))
}

function markerIcon(color, variant = 'default') {
  if (variant === 'collected') {
    return L.divIcon({
      className: 'gis-marker-wrapper',
      html: '<span class="gis-marker-collected" title="Collected">✓</span>',
      iconSize: [24, 24],
      iconAnchor: [12, 12],
      popupAnchor: [0, -12],
    })
  }
  if (variant === 'next') {
    return L.divIcon({
      className: 'gis-marker-wrapper',
      html: `<span class="gis-marker gis-marker-next" style="--marker-color:${color}"></span>`,
      iconSize: [28, 28],
      iconAnchor: [14, 14],
      popupAnchor: [0, -14],
    })
  }
  return L.divIcon({
    className: 'gis-marker-wrapper',
    html: `<span class="gis-marker" style="--marker-color:${color}"></span>`,
    iconSize: [24, 24],
    iconAnchor: [12, 12],
    popupAnchor: [0, -12],
  })
}

function vehicleIcon(vehicleId, status) {
  const shortLabel = String(vehicleId || 'V').replace(/^VEH_0?/, 'V')
  const cls =
    String(status || '').toUpperCase() === 'COLLECTED'
      ? 'gis-vehicle-marker gis-vehicle-completed'
      : 'gis-vehicle-marker'
  return L.divIcon({
    className: 'gis-marker-wrapper',
    html: `<span class="${cls}" title="${vehicleId}">${shortLabel}</span>`,
    iconSize: [32, 32],
    iconAnchor: [16, 16],
    popupAnchor: [0, -16],
  })
}

function depotIcon() {
  return L.divIcon({
    className: 'gis-marker-wrapper',
    html: '<span class="gis-depot-marker" title="Simulated depot">D</span>',
    iconSize: [34, 34],
    iconAnchor: [17, 17],
    popupAnchor: [0, -17],
  })
}

/**
 * Fit bounds only on initial load or when the routeKey / bin set changes,
 * so collecting a bin does not reset the user's map view to the starting area.
 */
function FitMapBounds({ positions, boundsKey }) {
  const map = useMap()
  const lastFittedKeyRef = useRef(null)

  useEffect(() => {
    if (!positions.length) return
    if (lastFittedKeyRef.current === boundsKey) return
    lastFittedKeyRef.current = boundsKey

    if (positions.length === 1) {
      map.setView(positions[0], 14)
      return
    }
    map.fitBounds(positions, { padding: [35, 35], maxZoom: 15 })
  }, [map, positions, boundsKey])

  return null
}

function getOrderedStops(route) {
  return (route?.stops || [])
    .slice()
    .sort((a, b) => Number(a.stop_number || 0) - Number(b.stop_number || 0))
}

function getRemainingStops(route) {
  return getOrderedStops(route).filter(
    (stop) => String(stop?.collection_status || 'PENDING').toUpperCase() !== 'COLLECTED',
  )
}

function getNextStopBinId(route) {
  if (route?.next_stop_bin_id) return route.next_stop_bin_id
  const remaining = getRemainingStops(route)
  const inProgress = remaining.find(
    (stop) => String(stop?.collection_status || '').toUpperCase() === 'IN_PROGRESS',
  )
  return (inProgress || remaining[0])?.bin_id || null
}

export default function GISMap({ bins = [], routes = [], routeKey = null }) {
  // Deduplicate bins by id and skip any rows missing valid GPS coordinates
  const uniqueBinsMap = new Map()
  bins.forEach((bin) => {
    if (!bin?.id || uniqueBinsMap.has(bin.id)) return
    if (!isValidCoord(bin.latitude) || !isValidCoord(bin.longitude)) return
    uniqueBinsMap.set(bin.id, bin)
  })
  const validBins = Array.from(uniqueBinsMap.values())

  // Build lookup of stop assignment and next-stop highlight by bin_id
  const stopByBinId = new Map()
  routes.forEach((route) => {
    const nextStopBinId = getNextStopBinId(route)
    const vehicleStatus = String(route.vehicle_status || 'PENDING').toUpperCase()
    getOrderedStops(route).forEach((stop) => {
      if (stop?.bin_id && !stopByBinId.has(stop.bin_id)) {
        const status = String(stop.collection_status || 'PENDING').toUpperCase()
        stopByBinId.set(stop.bin_id, {
          vehicleId: route.vehicle_id,
          vehicleName: route.vehicle_name || route.vehicle_id,
          vehicleStatus,
          stop,
          isNextStop: status !== 'COLLECTED' && (Boolean(stop.is_next_stop) || stop.bin_id === nextStopBinId),
        })
      }
    })
  })

  const resolvedVehicles = routes.map((route) => ({
    route,
    position: resolveVehiclePosition(route),
    remainingStops: getRemainingStops(route),
    nextStopBinId: getNextStopBinId(route),
  }))

  const binPositions = validBins.map((bin) => [Number(bin.latitude), Number(bin.longitude)])
  const activeRoutePositions = resolvedVehicles.flatMap(({ remainingStops }) =>
    remainingStops
      .filter((stop) => isValidCoord(stop?.latitude) && isValidCoord(stop?.longitude))
      .map((stop) => [Number(stop.latitude), Number(stop.longitude)]),
  )
  const vehiclePositions = resolvedVehicles.map(({ position }) => [
    position.latitude,
    position.longitude,
  ])
  const depotPosition = [SIMULATED_DEPOT.latitude, SIMULATED_DEPOT.longitude]

  const allPositions = [
    ...binPositions,
    ...activeRoutePositions,
    ...vehiclePositions,
    depotPosition,
  ]
  const center = vehiclePositions[0] || binPositions[0] || depotPosition

  // Key changes only when the active route key or set of valid bin IDs changes
  const boundsKey = `${routeKey || 'no-route'}::${validBins
    .map((b) => b.id)
    .sort()
    .join(',')}`

  return (
    <article className="chart-card gis-card">
      <div className="card-heading">
        <div>
          <h2>GIS route map</h2>
          <p>
            Live bin locations with simulated stop-based vehicle tracking (not real GPS)
          </p>
        </div>
        <div className="map-legend" aria-label="Map legend">
          <span><i className="legend-dot legend-normal" />Normal</span>
          <span><i className="legend-dot legend-warning" />Warning</span>
          <span><i className="legend-dot legend-critical" />Critical</span>
          <span><i className="legend-progress" />Next / Active</span>
          <span><i className="legend-collected">✓</i>Collected</span>
          <span><i className="legend-vehicle">V</i>Vehicle</span>
          <span><i className="legend-depot">D</i>Simulated depot</span>
        </div>
      </div>

      <div className="gis-map-wrap">
        <MapContainer center={center} zoom={13} scrollWheelZoom className="gis-map" zoomControl>
          <TileLayer
            attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
            url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
          />
          <FitMapBounds positions={allPositions} boundsKey={boundsKey} />

          <Marker position={depotPosition} icon={depotIcon()}>
            <Popup>
              <div className="map-popup">
                <strong>{SIMULATED_DEPOT.name}</strong>
                <span>{SIMULATED_DEPOT.id} · Synthetic reference</span>
                <dl>
                  <div><dt>Latitude</dt><dd>{SIMULATED_DEPOT.latitude}</dd></div>
                  <div><dt>Longitude</dt><dd>{SIMULATED_DEPOT.longitude}</dd></div>
                </dl>
              </div>
            </Popup>
            <Tooltip direction="top" offset={[0, -14]}>{SIMULATED_DEPOT.name}</Tooltip>
          </Marker>

          {validBins.map((bin) => {
            const lat = Number(bin.latitude)
            const lng = Number(bin.longitude)
            const priority = String(bin.priority || 'UNKNOWN').toUpperCase()
            const assigned = stopByBinId.get(bin.id)
            const collectionStatus = String(assigned?.stop?.collection_status || 'PENDING').toUpperCase()
            const isCollected = Boolean(assigned && collectionStatus === 'COLLECTED')
            const isNext = Boolean(assigned?.isNextStop && !isCollected)

            const color = isCollected
              ? '#64748b'
              : isNext || (assigned && collectionStatus === 'IN_PROGRESS')
                ? '#2563eb'
                : priority === 'CRITICAL'
                  ? '#ef5b5b'
                  : priority === 'WARNING'
                    ? '#e8a52a'
                    : priority === 'NORMAL'
                      ? '#35a96f'
                      : '#8b9590'

            const variant = isCollected ? 'collected' : isNext ? 'next' : 'default'

            return (
              <Marker key={bin.id} position={[lat, lng]} icon={markerIcon(color, variant)}>
                <Popup>
                  <div className="map-popup">
                    <strong>{bin.id}</strong>
                    <span>{bin.location_name || 'Location unavailable'}</span>
                    <dl>
                      <div><dt>Fill</dt><dd>{bin.current_fill == null ? '--' : `${bin.current_fill}%`}</dd></div>
                      <div><dt>Priority</dt><dd>{priority}</dd></div>
                      <div><dt>Waste</dt><dd>{bin.waste_volume_litres == null ? '--' : `${bin.waste_volume_litres} L`}</dd></div>
                      <div><dt>Capacity</dt><dd>{bin.capacity_litres == null ? '--' : `${bin.capacity_litres} L`}</dd></div>
                    </dl>
                    {assigned && (
                      <span>
                        Assigned: {assigned.vehicleId} (Stop #{assigned.stop.stop_number}) · {collectionStatus.replaceAll('_', ' ')}
                        {isNext ? ' · NEXT STOP' : ''}
                      </span>
                    )}
                  </div>
                </Popup>
                <Tooltip direction="top" offset={[0, -10]}>
                  {bin.id}
                  {assigned ? ` · #${assigned.stop.stop_number} (${collectionStatus}${isNext ? ' · NEXT' : ''})` : ''}
                </Tooltip>
              </Marker>
            )
          })}

          {resolvedVehicles.map(({ route, position, remainingStops }, routeIndex) => {
            // Only connect vehicle's CURRENT position to REMAINING uncollected stops
            const points = remainingStops
              .filter((stop) => isValidCoord(stop?.latitude) && isValidCoord(stop?.longitude))
              .map((stop) => [Number(stop.latitude), Number(stop.longitude)])
            if (!points.length) return null

            const color = ROUTE_COLORS[routeIndex % ROUTE_COLORS.length]
            const routePoints = [[position.latitude, position.longitude], ...points]
            const remDist = route.remaining_distance_km ?? route.distance_km

            return (
              <Polyline
                key={`route-line-${route.vehicle_id || routeIndex}`}
                positions={routePoints}
                pathOptions={{
                  color,
                  weight: 4,
                  opacity: 0.86,
                  dashArray: routeIndex === 0 ? undefined : '8 5',
                }}
              >
                <Popup>
                  <div className="map-popup">
                    <strong>{route.vehicle_name || route.vehicle_id}</strong>
                    <span>
                      {points.length} remaining stop{points.length === 1 ? '' : 's'}
                      {remDist != null ? ` · ${remDist} km` : ''}
                      {' · '}
                      {String(route.vehicle_status || 'PENDING').replaceAll('_', ' ')}
                    </span>
                    <span>From: {formatVehiclePositionLabel(position)}</span>
                  </div>
                </Popup>
              </Polyline>
            )
          })}

          {resolvedVehicles.map(({ route, position, remainingStops, nextStopBinId }, routeIndex) => {
            const vStatus = String(route.vehicle_status || 'PENDING').toUpperCase()
            const posLabel = formatVehiclePositionLabel(position)
            return (
              <Marker
                key={`vehicle-${route.vehicle_id || routeIndex}`}
                position={[position.latitude, position.longitude]}
                icon={vehicleIcon(route.vehicle_id, vStatus)}
              >
                <Popup>
                  <div className="map-popup">
                    <strong>{route.vehicle_name || route.vehicle_id}</strong>
                    <span>
                      {route.vehicle_id} · {posLabel}
                    </span>
                    <dl>
                      <div><dt>Status</dt><dd>{vStatus.replaceAll('_', ' ')}</dd></div>
                      <div><dt>Remaining</dt><dd>{remainingStops.length} stop{remainingStops.length === 1 ? '' : 's'}</dd></div>
                      <div><dt>Next stop</dt><dd>{nextStopBinId || 'None'}</dd></div>
                      <div><dt>Load</dt><dd>{route.total_load_litres ?? '--'} L</dd></div>
                      <div><dt>Utilization</dt><dd>{route.capacity_utilization_pct ?? '--'}%</dd></div>
                      <div><dt>Coords</dt><dd>{position.latitude.toFixed(4)}, {position.longitude.toFixed(4)}</dd></div>
                    </dl>
                  </div>
                </Popup>
                <Tooltip direction="top" offset={[0, -14]}>
                  {route.vehicle_name || route.vehicle_id} · {posLabel} ({vStatus.replaceAll('_', ' ')})
                </Tooltip>
              </Marker>
            )
          })}
        </MapContainer>
      </div>
    </article>
  )
}
