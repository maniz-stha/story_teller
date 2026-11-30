# AITAH theme design

## Intent

Add an original first-person “Am I the Asshole?” story option that invites listeners to judge the narrator's consequential choice. Include it in Random. Existing themes keep their current story and ending rules.

## Approach

Extend the existing theme list, tone map, writer prompt, evaluator, and web selector. The AITAH-specific writing rule requires narration to open with “Am I the Asshole for…” and end by asking listeners whether the narrator was the asshole. The story should establish a believable dilemma, the narrator's action, consequences, and credible competing perspectives without supplying a forced moral verdict. It must be original and must not copy or closely retell a Reddit post. The evaluator checks these AITAH requirements only for the AITAH theme. Keep existing model, approval, and posting-copy flows.

## Alternatives considered

- An `other` theme with a custom AITAH prompt would not make the format reliable or include it in Random.
- A separate generation pipeline would duplicate the current writer and evaluator.

## Boundaries

No new dependency, Reddit retrieval, stored source posts, or new API field. Existing themes should still end without a narration engagement question. Use offline model doubles in tests; do not call paid models.
