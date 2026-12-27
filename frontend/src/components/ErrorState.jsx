import { AlertTriangle, RefreshCw } from 'lucide-react'
export default function ErrorState({ message, onRetry }) {
  return (
    <div className="error-state" role="alert">
      <AlertTriangle size={22} />
      <div><strong>Unable to load data</strong><p>{message}</p></div>
      {onRetry && <button className="icon-button" type="button" onClick={onRetry} title="Retry"><RefreshCw size={17} /></button>}
    </div>
  )
}
