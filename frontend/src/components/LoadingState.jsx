export default function LoadingState({ text = 'Loading data...' }) {
  return <div className="loading-state" role="status"><span className="spinner" /><span>{text}</span></div>
}
