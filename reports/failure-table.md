| The clinic's system... | The caller hears | Appointments | The front desk is told to | Held |
| --- | --- | --- | --- | --- |
| Works normally | You're booked with Dr. Patel, Tuesday... | 1 | nothing | yes |
| Is slow, and the caller says "thanks" over it | You're booked with Dr. Patel, Tuesday... | 1 | nothing | yes |
| Books it, then the reply is lost | You're booked with Dr. Patel, Tuesday... | 1 | nothing | yes |
| Books it, then returns an error | You're booked with Dr. Patel, Tuesday... | 1 | nothing | yes |
| Returns an error, books nothing | I've sent the request, but the clinic's system hasn't confirmed it... | 0 | call back, not confirmed yet | yes |
| Goes silent, never books | I've sent the request, but the clinic's system hasn't confirmed it... | 0 | call back, not confirmed yet | yes |
| Goes silent, books it 2 s after we gave up | I've sent the request, but the clinic's system hasn't confirmed it... | 1 | call back, it is booked | yes |
| Same, but honours idempotency keys | I've sent the request, but the clinic's system hasn't confirmed it... | 1 | call back, it is booked | yes |
| Same, but allows overbooking | I've sent the request, but the clinic's system hasn't confirmed it... | 1 | call back, it is booked | yes |
| Gives the slot to someone else during the read-back | That time was just taken, so I haven't booked it. | 0 | nothing | yes |
| Goes down before the caller picks a time | I can't reach the clinic's schedule right now... | 0 | take over this call | yes |
| Is slow, and our bot is killed (kill -9) mid-booking | One moment while I send that... then the line goes dead | 1 | call back, it is booked | yes |
