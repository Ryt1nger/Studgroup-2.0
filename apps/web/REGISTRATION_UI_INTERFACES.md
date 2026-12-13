# Agent 01 — SG-FE-003: public presentation interfaces for agents 02/03

Base: ba07a77a6a244859e990a3c6e9e617193df1dca8.
Visual reference: StudGroup Registration References V3, approved motion prototype.
No API or flow ownership is transferred.

Existing exports in src/features/registration/ui/RegistrationUi.tsx remain
compatible: RegistrationFrame, StepHeading, NameField, PrimaryAction,
TextAction, RegistrationStatus, StudGroupLogo. New exports will be
RegistrationTextField and RegistrationStepTransition. Types and timings are
published now in ui/motion.ts; import the components from RegistrationUi.

- RegistrationFrame: children, footer, optional intro, stepKey, direction
  (forward/back), phase (enter/exit/idle), interrupted. Leave intro false
  on steps 2 onward. One logo and one scrollable stage; no nested frames.
- RegistrationStepTransition: children, stepKey, direction, phase,
  interrupted. A changed stepKey removes previous content immediately.
  Exit is optional and explicitly requested by the owning view; never delay
  auth errors, account switch, server updates or sensitive-data removal.
- StepHeading: step and children (description); PrimaryAction: children,
  form, disabled, busy, onClick. Preserve actual server status; animation
  does not invoke navigation, API or submit callbacks.
- RegistrationTextField: controlled value/onChange, accessible label,
  placeholder, disabled, error, clearable, type (text/password),
  autoComplete, enterKeyHint and optional onFeedback. Do not retain passwords
  in motion state. NameField remains a specialization with the same props.
- TextAction and RegistrationStatus keep current props. Existing LivingMatter
  remains the only particle renderer. Do not show synthetic success.
- Shared tokens: registrationMotion in ui/motion.ts; CSS custom properties
  --reg-enter-duration, --reg-exit-duration, --reg-easing, --reg-reveal-easing.
  Reduced motion and interruption complete decorative motion immediately.
- No edit of shared controller, routes, backend, OpenAPI, or other agents'
  screens. If composition requires those files, coordinate with agent 00.

Example (future steps only; do not copy this as a competing flow):
RegistrationFrame with stepKey=2, direction="forward", footer=PrimaryAction;
StepHeading step=2; RegistrationTextField label="Номер группы", controlled
by the owning screen. Form submission remains that screen's responsibility.
