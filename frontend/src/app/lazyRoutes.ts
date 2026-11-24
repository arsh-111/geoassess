// Cesium is heavy: the workspace route is its own chunk (also prefetched on tile hover).
export const loadWorkspace = () => import('../features/workspace/WorkspacePage');
