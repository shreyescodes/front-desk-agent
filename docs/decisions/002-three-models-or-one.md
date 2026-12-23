# 2. Separate models for hearing, thinking and speaking, or one that does it all?

Speech-to-speech models answer faster and sound warmer. This repo uses three separate steps.

| Option | You get | It costs |
|---|---|---|
| **A. Three steps, and the model never speaks** | Every sentence a caller can hear is in one file (`core/lines.py`) that a clinic can read and approve | Slower replies, and it sounds like a form being read out |
| B. Three steps, the model writes the words | More natural talk | Something has to check every sentence before it is spoken. A filter caught 8 of 20 ways of saying "you're booked" |
| C. One speech-to-speech model | The fastest and most natural | There is no text to stop before it is heard. The promise in the README cannot be kept by code, only hoped for |

**Today: A.** The claim is about what callers are told, so the words have to pass through a place where code can
say no. With C there is no such place.

**What would change this:** a speech model that must have its words approved before it plays them, or evidence that
callers hang up on A. Measure that in the 20 calls: does anybody sound annoyed, and at which line?

## Decision

*Yours to write: which one, why, and what you are giving up. Then date it.*
