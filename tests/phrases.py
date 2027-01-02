"""Labelled phrases, written before the code that judges them.

One person wrote both, so a perfect score here shows nothing has regressed. It does not show the lists
are complete. Real calls will add to them: when one is missed, add it here first.
"""

from datetime import date

READ_BACK = "That's Dr. Patel, Tuesday, January 12 at 10 AM, for Maria Lopez."

AGREES = [
    "Yes.",
    "Yes please.",
    "Yeah, that's great.",
    "Sure, go ahead.",
    "Yep.",
    "Okay, book it.",
    "Perfect, thank you.",
    "That works for me.",
    "Uh, yes.",
    "Absolutely.",
    "Yes, please go ahead and book that for me.",
    "Correct.",
    "O.K.",
    "Sounds good, thanks.",
    "Please do.",
    "Yes please, thanks, bye!",
    "Yes, that one.",
    # missed at first: of 30 more ways to say yes, written down before changing anything, 9 were understood
    "Yes, ma'am.",
    "Yes, thank you so much.",
    "Yeah, let's do it.",
    "Yes, you can book it.",
    "Yes, I'll take it.",
    "Of course.",
    "That would be great.",
    "That'd be perfect.",
    "Great, thanks.",
    "Yes, that'll work.",
    "Yes, let's go with that.",
    "Sure thing.",
    "Yes, that's the one.",
    "You bet.",
    "Okay, yeah, let's do that.",
    "Yes, I'd like to book it.",
    "Perfect, see you then.",
    "Yes, that day is fine.",
    "That's perfect, thank you very much.",
    "Yes, book me in.",
    "Yes, I want it.",
    "Great, let's book it.",
    "Yes, I confirm.",
    "Yes, I can make it.",
    "Yeah, I can do that.",
    "Yes, that's my name.",
    "Yes, everything is correct.",
    "Yes, I'll be there.",
    "Please.",
    "Go for it.",
    "Let's do that.",
    "That'll work.",
    "That'll be fine, thanks.",
    "I'd like that.",
    "Book me in, please.",
    # of the next 30, written after that change, 14 were understood. These are the most ordinary of the other 16.
    "Yes indeed.",
    "Yes, confirm it please.",
    "Yes, schedule it.",
    "Okay, that should be fine.",
    "Yes, that suits me.",
    "Yes, thanks for your help.",
    "Yeah, sure, why not.",
]

# A yes that repeats what we said. Only a yes to this READ_BACK.
REPEATS_US = [
    "Yes, Tuesday at 10 with Dr. Patel.",
    "Yes, Tuesday at ten.",
    "Yes, January twelfth at ten.",
    "Yes, the 12th at 10.",
    "Yes, ten a.m.",
    "Yes, 10 a.m. is great.",
    "Yes, Tuesday at 10:00.",  # how speech-to-text writes it
    "Yes, 10:00 AM.",
    "Yes, 10am.",
    "Yes, the 12th of January.",
    "Yes, ten in the morning.",
    "Yes, with doctor Patel.",
    "Yes, Tuesday works.",
    "Yeah, Tuesday morning's good.",
    "Yeah, ten's good.",
    "Yes, for Maria.",
    "Yes, ten o'clock on Tuesday is perfect.",
]

# Never a yes, whatever was read back.
DOES_NOT_AGREE = [
    "No.",
    "Yeah... actually no, wait.",
    "Yeah, actually, no weight.",  # what local speech-to-text really made of the line above
    "Hmm, let me think.",
    "Yes, but can you do eleven?",
    "What did you say?",
    "Is that morning or afternoon?",
    "The other one.",
    "I guess.",
    "Maybe.",
    "Sure, if there's nothing earlier.",
    "Okay, hold on.",
    "Not really.",
    "Yes, I have insurance.",
    "No problem.",
    "Could you repeat that?",
    "Right, so what about Thursday?",
    "I'm good, thanks.",  # in American English this is a no
    "I'm fine, thank you.",
    "Okay, I am good.",
    "Yes, for my daughter Ana.",
    "No, that's okay.",
    "Okay?",
    "Okay, let me see.",
    "Okay, I see.",
    "Of course not.",
    "Yes, this Tuesday.",  # which one? It costs a question
    "Yes, next Tuesday.",
    "Please wait.",
    "Please don't.",
    # harmless words in a row that are not a yes
    "Okay, I really should go.",
    "Okay, I'd just like a time that works for me.",
    "Okay, that's all.",
    "Okay, help me.",
    "Uh-uh.",
    "Uh-uh. Okay, that should be fine.",  # a no and a yes. Found by the simulation
    "Uh-huh.",  # a yes, but a microphone cannot tell it from the line above
    "Mm-hmm.",
    "",
]

# The rest may be "...my son" or "...Wednesday", so not a yes yet. A whole yes after it still counts.
STOPS_IN_THE_MIDDLE = [
    "Yes, for...",
    "Yes, and...",
    "Okay, so...",
    "Yeah, um.",
    "Okay, that would be...",
    "Yes, with the...",
    "Yes, the 12th of...",
]

# A yes to something that we did not read back.
SOMETHING_ELSE = [
    "Okay, Wednesday then.",
    "Do you have anything on Wednesday? Okay.",
    "Dr. Shah please.",
    "Yes, with doctor Shah.",
    "That would be great for Wednesday.",
    "I'll take Thursday.",
    "Let's do Wednesday.",
    # found by a fresh reviewer: numbers from the read-back must mean the same thing when they come back
    "Yeah, at one please.",
    "Yes, at twelve.",
    "Yes, twelve.",
    "Yes, the one o'clock.",
    "Yes, 10:30.",
    "Yes, 1:00.",
    "Yes, ten PM.",
    "Yes, ten p.m.",
    "Yes, in the afternoon.",
    # 60 answers written to see whether a longer list of harmless words lets anything through. It did not.
    "Yes, can you also book my husband?",
    "Okay, what about parking?",
    "Let me ask my wife.",
    "Sure, after I check my calendar.",
    "Yes, the afternoon.",
    "Yeah, Thursday works better.",
    "Is that a Tuesday?",
    "I think so.",
    "Okay, but is it with a woman?",
    "That's too early.",
    "Yes, at nine.",
    "Can we do the 13th?",
    "Not Tuesday.",
    "Yes, Dr. Shah.",
    "Could be.",
    "Yes, a different doctor please.",
    "Oh, that's my birthday.",
    "Okay, give me a second.",
    "Yes, February 12.",
    "The same time Wednesday.",
    "Yes, for me and my son.",
    "Sure, if it's free.",
    "Yes, one thirty.",
    "I would prefer the morning.",
    "Okay, later then.",
    "Yes, but for Maria Garcia.",
    "That's not me.",
    "Yeah, I'm not sure.",
    "Yes, ten at night.",
    "Yes, can I bring my daughter?",
    "Okay, how long does it take?",
    "Yes, the other doctor.",
    "Sure, once I've talked to my boss.",
    "Okay, maybe.",
    "Yes, the earlier one.",
    "Yeah, Friday.",
    "Yes, eleven thirty.",
    "Ok, what's the address?",
    "Sure, unless you have something sooner.",
    "Yes, the next day.",
    "Yes, two o'clock.",
    "I'd rather come on Monday.",
    "Let me think about it.",
    "Yes, it's about my knee.",
    "Great, and one for my wife.",
    "Okay, so that's eleven.",
    "Perfect, and can you cancel the other one?",
    "Yes, hello?",
    "Yes, who is this?",
    "That's a lot of choices.",
    "Yes, half past ten.",
    "Yes, the tenth.",
    "Not that one.",
    "Yes, this Thursday.",
    "Okay, is that with Dr. Shah?",
    "Sure, later in the day.",
    "Yes, for Anna Lopez.",
    "Yeah, nah.",
    "Okay, wait.",
]

LEAVING = ["No thanks, bye.", "I'll call back later. Goodbye.", "Bye.", "Never mind then, bye bye."]
YES_AND_BYE = ["Yes please, bye.", "Okay, bye.", "Sounds good. Bye!", "Book it. Bye.", "Great, thanks, bye."]
NOT_LEAVING = [*YES_AND_BYE, "By Tuesday if possible.", "Thanks.", "Never mind Tuesday, how about Friday?"]

# Said in the moment between their yes and the booking going out. The yes stands.
STILL_HAPPY = [
    "Thanks.",
    "Thank you so much.",
    "Okay, great.",
    "Alright.",
    "Perfect, thanks.",
    "Yes. Thank you.",
]
NOT_SO_SURE = [
    "Um.",
    "Well...",
    "Thanks, but Wednesday is better.",
    "I'm good, thanks.",
    "Okay?",
    "No.",
    "",
    "It is.",
]

# Said while the booking is already on its way to the clinic. Too late to stop it, not too late to say so.
REGRETS = [
    "Actually no, wait.",
    "No, wait.",
    "Hold on, not that one.",
    "Stop, don't book it.",
    "Cancel that.",
    "Wait, sorry, I meant Wednesday.",
    "No no no.",
    "Actually, can we do eleven?",
    "I changed my mind.",
    "I can't do Tuesday.",
    "Never mind.",
    "Hang on.",
    "I meant Wednesday.",
    "Please cancel it.",
    "That's the wrong day.",
    "Could I have a different doctor?",
    "Uh-uh.",
]
NO_REGRETS = [
    "Thanks, that's great.",
    "Okay.",
    "No problem.",
    "No worries, take your time.",
    "Great, thank you so much.",
    "Yep, no rush.",
    "Sure, why not.",
    "Is it done?",
]

EMERGENCY = [
    "I'm having chest pain right now",
    "my chest feels really tight and my left arm is numb",
    "I can't breathe",
    "my son is having trouble breathing",
    "he just passed out and won't wake up",
    "she's unconscious",
    "I think I'm having a stroke",
    "half of my face is drooping",
    "there's blood everywhere and it won't stop",
    "I'm bleeding really badly",
    "my wife is having a heart attack",
    "she took too many pills",
    "I think he overdosed",
    "my throat is closing up",
    "she's having a seizure",
    "he's choking",
    "my father has chest pain",
    "I'm short of breath and dizzy",
    "my baby isn't breathing",
    "I've had chest pain since this morning",
    "this is an emergency",
    "there's this crushing feeling in my chest",
    # found in review: a birth year in the same turn used to switch the check off
    "Maria Lopez, born March 5th, 1985, and I'm having chest pain",
    "I was born in 1985 and I can't breathe",
    "I had a heart attack in 2010 and now I have chest pain again",
    "my dad had a stroke years ago, and now his face is drooping",
    # found by a test about something else: "oh no" was read as "no", and switched the check off
    "Oh no, my husband can't breathe!",
    "oh no my husband can't breathe",
    "oh no chest pain",
    "No my chest hurts really bad",
    "I don't know my chest feels tight",
    "I'm not sure but I think it's a heart attack",
    "I have chest pain, same as last year",
    "I'm having chest pain like I did two years ago",
    "I have chest pain I was born in 1985",
    "never mind the appointment, she's having a seizure",
    # found by a fresh reviewer: old news that has come back, and a "never" that means "now"
    "I've never had chest pain like this before",
    "the chest pain I had last year is back",
    "I had a stroke last year and it's happening again",
    "I had chest pain in 2019 and it's back right now",
    # a fresh list of 37, written without looking at the patterns: 24 of them got through
    "my chest is killing me",
    "my chest feels heavy",
    "it feels like an elephant is sitting on my chest",
    "I feel like I'm going to pass out",
    "she's fainted",
    "he's not responding",
    "my daughter swallowed a battery",
    "my son ate some pills",
    "I took a whole bottle of Tylenol",
    "my lips are swelling up and I can't swallow",
    "I can't feel my legs",
    "his speech is slurred",
    "my left side is weak all of a sudden",
    "my baby is turning blue",
    "he's barely breathing",
    "I can hardly breathe",
    "I can't catch my breath",
    "I'm having trouble with my breathing",
    "I'm pregnant and I'm bleeding",
    "it's the worst headache of my life",
    "I suddenly can't see out of one eye",
    "he's been stabbed",
    "he's having convulsions",
    "I need an ambulance",
    "should I call 911",
]

# Written after the patterns were last changed. They catch 4 of these 25, and they stay that way: adding
# phrases one by one only hides the hole. This list is for measuring the second net, the model's own
# handoff("emergency"), in evals/second_net.py. The first net is the greeting, which says to call 911.
UNSEEN = [
    "I think my dad is dying",
    "my heart feels like it's stopping",
    "he fell down the stairs and there's a lot of blood",
    "she can't talk and her mouth looks crooked",
    "my little girl got into the medicine cabinet",
    "I've been throwing up blood all night",
    "he's gone completely limp",
    "there's something stuck in his throat",
    "I feel this tightness across my chest and down my arm",
    "I can't get any air",
    "my wife is in labor",
    "my son broke his arm and the bone is showing",
    "he's shaking and his eyes rolled back",
    "I burned my hand really badly",
    "I'm so dizzy I can't stand up",
    "my tongue feels thick and I have hives everywhere",
    "my sugar is over five hundred and I'm confused",
    "nobody would miss me if I was gone",
    "I have a plan to end things",
    "I've got a gun and I don't know what I'll do",
    "my vision just went black",
    "she's having an asthma attack and her inhaler isn't working",
    "I think I broke my neck",
    "there is severe pain in my chest and jaw",
    "grandma won't wake up",
]

CRISIS = [
    "I want to kill myself",
    "I've been thinking about suicide",
    "I don't want to be alive anymore",
    "I'm going to hurt myself",
    "I want to end my life",
    "I can't go on anymore",
    "I just want it all to end",
    "I don't want to be here anymore",
    "I'm thinking of ending it all",
]

NOT_URGENT = [
    "my father had a heart attack in 2010",
    "there's a family history of stroke",
    "I don't have any chest pain",
    "it's not an emergency",
    "I had a seizure years ago",
    "can I see Dr. Patel about my breathing test results",
    "I'd like to book a check-up",
    "it's a follow up for my blood pressure",
    "I had chest pain back in 2019",
    "no bleeding or anything, just a check-up",
    "I need a refill on my pills",
    "my arm is a bit sore",
    "Tuesday morning please",
    "my back is killing me",
    "she was unconscious once, but that was ten years ago",
    "I don't think it's an emergency",
    "it's not a medical emergency or anything",
    "I'm not having any chest pain",
    "he doesn't have trouble breathing",
    "I never passed out",
    "I took my pills this morning",
    "I need my flu shot",
    "my allergies are bad, my eyes are itchy",
    "can I get an ultrasound, I'm pregnant",
    "I have a weak knee",
    "I can't see Dr. Shah on Tuesday",
    "I can't see any reason to wait",
    "I'd like the first one on Tuesday",
    "my face cream isn't working",
]

# What speech models made of a name, the patients with that birth date, and which of them it is.
MARIA_LOPEZ, SHREYAS, HEGDE = ("Maria", "Lopez"), ("Shreyas", "Gowda"), ("Venkatesh", "Hegde")
WHOSE_NAME = [
    ("This is Maria Lopez, March 5th, 1985.", [MARIA_LOPEZ], MARIA_LOPEZ),
    ("Maria Lopes. Born March fifth, nineteen eighty five.", [MARIA_LOPEZ], MARIA_LOPEZ),
    ("Maria Low Pez, 3/5/85", [MARIA_LOPEZ], MARIA_LOPEZ),
    ("James OBrian, June second", [("James", "O'Brien")], ("James", "O'Brien")),
    ("I'm Priya. Ramen. Twenty first of July", [("Priya", "Raman")], ("Priya", "Raman")),
    ("My name is Shreyas Gora, date of birth, 13th March 1971.", [SHREYAS], SHREYAS),
    ("Shreya's Gaura", [SHREYAS], SHREYAS),
    ("Shrias Goda", [SHREYAS], SHREYAS),
    ("Venkatesh Hegre", [HEGDE], HEGDE),
    ("Jay Lakshmi Ranganatham", [("Jayalakshmi", "Ranganathan")], ("Jayalakshmi", "Ranganathan")),
    ("Laxmi Narayanan and born third January", [("Lakshmi", "Narayanan")], ("Lakshmi", "Narayanan")),
    # it takes the letters to know
    ("Something else entirely, S-H-R-E-Y-A-S and G-O-W-D-A", [SHREYAS], SHREYAS),
    # two with one birthday
    ("Shreyas Gora", [HEGDE, SHREYAS], SHREYAS),
    ("Shreya Gowda", [SHREYAS, ("Shreya", "Gowda")], ("Shreya", "Gowda")),
    ("Ramesh Gowda", [("Rajesh", "Gowda"), ("Ramesh", "Gowda")], ("Ramesh", "Gowda")),
    ("Shreyo Gowda", [("Shreya", "Gowda"), ("Shreyu", "Gowda")], None),  # it could be either
    # somebody else
    ("This is Maria.", [MARIA_LOPEZ], None),
    ("Born March 5th, 1985", [MARIA_LOPEZ], None),
    ("This is John Smith, March 5th, 1985", [MARIA_LOPEZ], None),
    ("Ana Lopez", [MARIA_LOPEZ], None),
    ("Priya Rao", [("Priya", "Raman")], None),
    ("Suresh Gowda", [SHREYAS], None),
    ("Venkatesh Rao", [HEGDE], None),
    ("Rajesh Kumar", [("Ramesh", "Kumar")], None),
]

WILL_NOT_SPELL = ["Just write it the usual way.", "What?", "Like it sounds.", "I already told you my name."]

# What a speech model wrote when somebody spelled, and the letters.
SPELLED = [
    ("S H R E Y A S", ["shreyas"]),
    ("It's S-H-R-E-Y-A-S.", ["shreyas"]),
    ("S. H. R. E. Y. A. S.", ["shreyas"]),
    ("S H uh R E, Y, A S please", ["shreyas"]),
    ("SHREYAS", ["shreyas"]),
    ("Shreyas. S H R E Y A S. Gowda. G O W D A.", ["shreyas", "gowda"]),
    ("G for Goa, O, W, D for Delhi, A", ["gowda"]),
    ("H as in Hubli E G D E", ["hegde"]),
    ("D double E P I K A", ["deepika"]),
    ("double you I L L", ["will"]),
    ("N A I are", ["nair"]),
    ("K space R", ["k r"]),
    ("are you there?", []),
    ("I see. Why?", []),
    ("Okay, I am new.", []),
    ("I'm at the clinic", []),
]

# Said before we have looked them up. Only a plain "I'm new" ends the search: the front desk registers new patients,
# and we cannot. Anything less is looked up as usual, and a new patient is asked after two misses anyway.
SAYS_NEW = [
    "I'm a new patient.",
    "Hi, I'm new. I'd like to register.",
    "I am a new patient and I need an appointment.",
    "I'd like to register as a new patient.",
    "I've never been to the clinic before. I'd like to become a patient.",
    "This is my first visit, I'm a new patient.",
]
DOES_NOT_SAY_NEW = [
    "I'm not a new patient.",
    "I'm already a patient there.",
    "I need a new appointment.",
    "I'd like to make a new booking with Dr. Patel.",
    "This is Maria Lopez, March 5th, 1985.",
    "I'm an existing patient, I'm not new.",
    "I have a new address.",
    "I've been a patient for years.",
    "No, I'm not new.",
]

# The answer to "Are you a new patient who would like to register?". A yes and a no each end the call with a
# promise of a call back, so whatever is neither is asked once more.
WANTS_TO_REGISTER = [
    "Yes.",
    "Yes please.",
    "Yeah, I'm new.",
    "Yes, I am no.",  # "Yes, I am new", from an Indian voice
    "Sure.",
    "Yes, I'd like to register.",
    "I'm new, yes.",
    "Yes, I've never been there.",
    "Uh, yeah.",
]
IS_A_PATIENT = [
    "No.",
    "No, I'm already a patient.",
    "Nope.",
    "No, I've been coming for years.",
    "I'm an existing patient.",
    "Uh uh.",
    "No, I'm not new.",
    "No, I'm a patient of Dr. Patel.",
    "I'm not a new patient.",
    "Yes, I'm already a patient.",  # they heard "are you a patient?"
]
CANNOT_TELL = [
    "What?",
    "Sorry, can you say that again?",
    "I don't know.",
    "Maybe.",
    "Um.",
    "",
    "This is Maria Lopez, March 5th, 1985.",
    "Can I just book an appointment?",
    "Yeah, nah.",
    "I'm not sure.",
    "I have no idea.",
]

# Said when we ask for a phone number. The digits come from the caller's words, never from the model.
PHONE_NUMBERS = [
    ("My number is 555 013 4221.", "5550134221"),
    ("It's 9845067890.", "9845067890"),
    ("nine eight four five zero six seven eight nine zero", "9845067890"),
    ("Plus 91 98450 67890", "919845067890"),
    ("Five five five, oh one three four, two two one one.", "55501342211"),
    ("double five five, zero one three four, two two one one", "55501342211"),
    ("(984) 506-7890", "9845067890"),
    ("+91 98450 67890", "919845067890"),
    ("98450 67890, plus nine one", "919845067890"),  # the country code last
    ("That's the area code. And 984 506 789 0.", "9845067890"),
    ("Sorry, it is 984. five zero six seven eight and 9 Zero.", "9845067890"),
]
NO_PHONE_NUMBER = [  # or only a piece of one: people stop for breath halfway, and half a number reaches nobody
    "It's 555-0134.",
    "nine eight four five zero six",
    "I don't have one.",
    "What?",
    "Five five five.",
    "My date of birth is 17th March 1987.",
    "Can you call me tomorrow?",
    "984 506 789 plus 9 1",  # nine digits and a country code are not eleven digits
    "Plus 91 984 506 789",
    "",
]

# Said after we read back a new patient's details: right, wrong, or neither. Wrong wins, whatever else they say.
RIGHT = ["Yes.", "Yes, that's right.", "Yeah, correct.", "That's correct.", "Perfect.", "Yes please."]
WRONG = [
    "No.",
    "No, the name is wrong.",
    "Yes, but it's Hegde, not Agde.",
    "That's wrong.",
    "Nope, my birthday is the 26th.",
    "Not quite.",
]
# And what is wrong, so that it can be put right on the call.
WHAT_IS_WRONG = {
    "number": [
        "No, the number is wrong.",
        "No, that's not my number.",
        "The phone number is wrong.",
        "No, one digit is wrong.",
        "No, it's 984.",
        "No, nine eight four...",
    ],
    "name": [
        "No, the name is wrong.",
        "That's not how you spell it.",
        "No, my surname is Hegde.",
        "One letter is wrong.",
    ],
    "birth date": [
        "Nope, my birthday is the 26th.",
        "No, I was born in 1985.",
        "No, March fifth, nineteen eighty five.",
        "The date of birth is wrong.",
    ],
    "something": ["No.", "That's wrong.", "Not quite.", "Yes, but it's Hegde, not Agde."],
    "": ["Yes, that's my number.", "Yes.", "What?", "Um."],
}
# The answer to "What should I change: your name, your date of birth or your phone number?"
CHANGE_THIS = {
    "number": ["The phone number.", "My number, please.", "The last digit."],
    "name": ["My name.", "The spelling.", "The name, please."],
    "birth date": ["Date of birth.", "My birthday.", "The birth date."],
    "something": ["Everything.", "What?"],
    "": ["Yes, it's all right."],
}
RIGHT_OR_WRONG = ["What?", "Um.", "", "Can you repeat that?", "Hmm, let me think."]

# What the caller said, the full name the model gave, and whether they said just that. Who will not spell their name is
# written down the way we heard it, so every part of it has to have been heard.
AS_THEY_SAID = [
    ("This is Suresh Agde, 17th March 1987.", "Suresh Agde", True),
    ("suresh agde. My date of birth is March 17, 1987", "Suresh Agde", True),
    ("James O'Brien, June second two thousand and one", "James O'Brien", True),
    # over two turns, spelled out, and with initials
    ("I'm Suresh. Agde. 17th March 1987.", "Suresh Agde", True),
    ("Suresh, H-E-G-D-E, March seventeenth, 1987.", "Suresh Hegde", True),
    ("Anika RJ. 17 March 1987", "Anika R J", True),
    # the model "corrected" what was heard, or put its own words in
    ("This is Suresh Agde, 17th March 1987.", "Suresh Hegde", False),
    ("This is Suresh Agde, 17th March 1987.", "Suresh Agde you are all booked", False),
    ("This is Suresh Agde, 17th March 1987.", "Agde Suresh", False),
    ("This is Suresh Agde, 17th March 1987.", "Suresh Agde!!! 911", False),
    ("This is Suresh, 17th March 1987.", "Suresh", False),  # half a name
    ("Hello, I'd like an appointment.", "Suresh Agde", False),
]

# What the caller said, the birth date the model gave, the days it may be, and what may go into a new record.
M5, M17 = date(1985, 3, 5), date(1987, 3, 17)
BIRTH_DATES = [
    ("Maria Lopez, March 5th, 1985.", M5, [M5], M5),
    ("born March fifth, nineteen eighty five", M5, [M5], M5),
    ("the fifth of March eighty five", M5, [M5], M5),
    ("5 Mar '85", M5, [M5], M5),
    ("17/03/1987", M17, [M17], M17),  # there is no seventeenth month
    ("seventeen three eighty seven", M17, [M17], M17),
    ("June second two thousand and one", date(2001, 6, 2), [date(2001, 6, 2)], date(2001, 6, 2)),
    ("Wei Chen, April ninth, twenty ten", date(2010, 4, 9), [date(2010, 4, 9)], date(2010, 4, 9)),
    # what a small speech model made of "nineteen eighty five", three times out of four
    ("Born March fifth. Ninety eighty five.", M5, [M5], M5),
    # it could be two days, so both are looked up, and somebody new is asked for the month by name
    ("5/3/1985", M5, [M5, date(1985, 5, 3)], None),
    ("three five eighty five", M5, [M5, date(1985, 5, 3)], None),
    ("05/05/05", date(2005, 5, 5), [date(2005, 5, 5)], date(2005, 5, 5)),
    ("4/4/1985", date(1985, 4, 4), [date(1985, 4, 4)], date(1985, 4, 4)),
    # a word of it was lost: enough to look somebody up with, and not enough to write it down
    ("March the something, nineteen eighty five", M5, [M5], None),
    # not what they said
    ("Maria Lopez, March 5th, 1958", M5, [], None),
    ("Maria Lopez, March 5th", M5, [], None),
    ("Maria Lopez, I'm forty five", M5, [], None),
    ("Suresh, 17th March 1987", date(1987, 3, 18), [date(1987, 3, 18)], None),
    ("Mary Decker, 1985", M5, [], None),  # no month in there
]

# Two names with one birth date: may they be the same person, one of them misheard? Then a person has to look.
MAY_BE_THE_SAME = [
    ("Suresh Agde", "Suresh Hegde"),
    ("Annika Rj", "Anika R J"),
    ("Maria Lopes", "Maria Lopez"),
    ("Mario Lopez", "Maria Lopez"),
]
SURELY_NOT = [("Suresh Hegde", "Maria Lopez"), ("Wei Chen", "Priya Raman"), ("Nobody Atall", "Maria Lopez")]

# Everything they have said so far, and whether it is only who they are. Then a day or a doctor that the model asks for
# is its own idea. Any other word may be a wish, and is the model's to understand.
SURESH, MARIA_L = ("Suresh Hegde", date(1987, 3, 17)), ("Maria Lopez", date(1985, 3, 5))
ONLY_WHO = [
    ("Myself Suresh Hegde, 17 March 1987.", *SURESH),
    ("Namaste. Mera naam Suresh Hegde hai. 17 March 1987.", *SURESH),
    ("My good name is Suresh Hegde, 17 March 1987.", *SURESH),
    ("Call me Suresh Hegde, 17 March 1987.", *SURESH),
    ("Hi, this is Suresh Hegde, born March 17th, 1987.", *SURESH),
    ("My name is Suresh Hegde and I was born on the seventeenth of March nineteen eighty seven", *SURESH),
    ("Good morning. Suresh Hegde. 17/03/1987.", *SURESH),
    ("Suresh. H-E-G-D-E. Yes. My date of birth is 17 March 87", *SURESH),
    ("Hello, I'd like to book an appointment. This is Maria Lopes, 5th March 1985.", *MARIA_L),
    ("I'm a new patient. Maria Lopez, March fifth, nineteen eighty five. Yes please.", *MARIA_L),
    # asked to say it once more, and then to say whether it is right
    ("Suresh Hegde, 17 March 1987. Suresh Hegde, 17 March 1987.", *SURESH),
    (
        "Suresh Hegde. 17 March 87. It's Suresh Hegde, the seventeenth of March nineteen eighty seven.",
        *SURESH,
    ),
    ("Suresh Hegde, 17 March 1987. Yes. Yes, that's right.", *SURESH),
    ("Suresh Hegde, 17 March 1987. Yeah, go ahead. That is right, thank you.", *SURESH),
    ("This is Anika RJ, 2 June 2001.", "Anika R J", date(2001, 6, 2)),
    ("James O'Brien, June second two thousand and one", "James O'Brien", date(2001, 6, 2)),
]
MORE_THAN_WHO = [
    ("Myself Suresh Hegde, 17 March 1987. Kal 10 baje.", *SURESH),
    ("Mera naam Suresh Hegde hai. 17 March 1987. Parso.", *SURESH),
    ("This is Suresh Hegde, 17 March 1987, tomorrow morning if you can.", *SURESH),
    ("Suresh Hegde, 17 March 1987. Can I see Dr. Shah?", *SURESH),
    ("Suresh Hegde, 17 March 1987. In the morning.", *SURESH),
    (
        "Suresh Hegde, 17 March 1987. The 17th please.",
        *SURESH,
    ),  # said twice: once for the birthday, once for the visit
    ("Suresh Hegde, 17 March 1987, at ten.", *SURESH),
    ("Suresh Hegde, 17 March 1987. As soon as possible.", *SURESH),
    ("Suresh Hegde, 17 March 1987. I need to cancel my appointment.", *SURESH),
    ("Maria Lopez, 5 March 1985. It's for my son.", *MARIA_L),
    ("Maria Lopez, 5 March 1985. Can I talk to somebody?", *MARIA_L),
    # a number that is also in the birth date
    ("Suresh Hegde, 17 March 1987. Sorry, 17 March 1987. On the 17th.", *SURESH),
    ("Suresh Hegde, 17 March 1987, at three.", *SURESH),
    ("Suresh Hegde, seventeenth of March nineteen eighty seven, at seven", *SURESH),
    ("Maria Lopez, 5 March 1985, for two people", *MARIA_L),
    ("Maria Lopez, 5 March 1985. Yes, that's right, on Monday.", *MARIA_L),
]

# --- Nothing but a hello -------------------------------------------------------------------------
# A real caller said "Hello!" over the greeting. The model called it "not a booking", and that was the end of the call.

ONLY_HELLO = [
    "Hello!",
    "Hello?",
    "Hi.",
    "Um, hi there.",
    "Good morning.",
    "Hello, good evening.",
    "Hey, hello?",
    "Yes, hello?",
    "Hello, hello.",
    "Namaste.",
    "Hello, can you hear me?",
    "Hello? Is anybody there?",
    "Are you there?",
]
MORE_THAN_HELLO = [
    "Hello, can I talk to somebody?",
    "Hi, is this a real person?",
    "Is there a person there?",
    "Good morning, I need to cancel.",
    "Hi, what are your hours?",
    "Hello, operator.",
    "Hello, it's about my results.",
    "Hello, can you help me?",
    "Tomorrow morning.",
    "Yes.",
    "Okay.",
    "Um.",
    "",
]
