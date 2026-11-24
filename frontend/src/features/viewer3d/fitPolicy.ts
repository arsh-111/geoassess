/**
 * When to fit the camera to the asset. Fit once when a model opens; if the sensors were not
 * loaded yet at that moment, refit exactly once when they arrive - unless the user already
 * moved the camera (pointer/wheel on the canvas or a fly-to). Sensor additions/deletions
 * afterwards never move the camera.
 */
export interface FitState<M> {
  model: M | null;
  fittedWithSensors: boolean;
  userMoved: boolean;
}

export function initialFitState<M>(): FitState<M> {
  return { model: null, fittedWithSensors: false, userMoved: false };
}

/** Returns whether to fit now; mutates `state` to record the decision. */
export function shouldFit<M>(state: FitState<M>, model: M, hasSensors: boolean): boolean {
  if (state.model !== model) {
    state.model = model;
    state.userMoved = false;
    state.fittedWithSensors = hasSensors;
    return true;
  }
  if (state.fittedWithSensors || !hasSensors || state.userMoved) return false;
  state.fittedWithSensors = true;
  return true;
}
