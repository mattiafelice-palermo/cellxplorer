//! When to re-apply the window's DWM frame attributes (Spec 138.5 U2).
//!
//! The attributes depend on whether the window draws the native caption, and DWM
//! squares the corners itself while the window is maximised. A drag-resize sends
//! a `Resized` event every frame; applying the same four attributes on each one
//! cost a round trip to DWM per frame. A resize now applies them only when the
//! decorated or maximised state differs from the last one applied; focus, theme
//! and scale changes still always apply, as before.
#![cfg_attr(not(target_os = "windows"), allow(dead_code))]

use std::collections::HashMap;
use std::sync::Mutex;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct FrameState {
    pub decorated: bool,
    pub maximized: bool,
}

#[derive(Default)]
pub struct FrameStates(Mutex<HashMap<String, FrameState>>);

impl FrameStates {
    /// Record `state` for the window `label` and say whether to apply the frame.
    pub fn should_apply(&self, label: &str, state: FrameState, resize_only: bool) -> bool {
        let mut states = self.0.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        let changed = states.get(label) != Some(&state);
        if changed {
            states.insert(label.to_string(), state);
        }
        changed || !resize_only
    }

    /// Drop a destroyed window's state, so a new window with its label starts afresh.
    pub fn forget(&self, label: &str) {
        self.0.lock().unwrap_or_else(|poisoned| poisoned.into_inner()).remove(label);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const RESTORED: FrameState = FrameState { decorated: false, maximized: false };
    const MAXIMIZED: FrameState = FrameState { decorated: false, maximized: true };

    #[test]
    fn a_drag_resize_applies_once_and_maximise_restore_apply_again() {
        let states = FrameStates::default();
        assert!(states.should_apply("main", RESTORED, true));
        for _ in 0..60 {
            assert!(!states.should_apply("main", RESTORED, true));
        }
        assert!(states.should_apply("main", MAXIMIZED, true));
        assert!(!states.should_apply("main", MAXIMIZED, true));
        assert!(states.should_apply("main", RESTORED, true));
        // The native startup caption giving way to the app's own changes the frame too.
        assert!(states.should_apply("main", FrameState { decorated: true, maximized: false }, true));
    }

    #[test]
    fn focus_theme_and_scale_changes_always_apply() {
        let states = FrameStates::default();
        assert!(states.should_apply("main", RESTORED, false));
        assert!(states.should_apply("main", RESTORED, false));
        assert!(!states.should_apply("main", RESTORED, true));
        assert!(states.should_apply("other", RESTORED, true));
    }

    #[test]
    fn a_destroyed_window_leaves_no_state() {
        let states = FrameStates::default();
        states.should_apply("main", RESTORED, true);
        states.should_apply("other", RESTORED, true);
        states.forget("other");
        assert_eq!(states.0.lock().unwrap().len(), 1);
        assert!(!states.should_apply("main", RESTORED, true));
        assert!(states.should_apply("other", RESTORED, true));
    }
}
