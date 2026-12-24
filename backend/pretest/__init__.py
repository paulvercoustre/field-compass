"""
The pilot pre-test: made-up interviews that go through a survey's form as Kobo
would run it, before anyone is in the field.

- ``expressions``: what a form's skip logic, constraints and calculations say.
- ``interview``: one interview, question by question, answered by a respondent.
- ``respondents``: who answers: made-up answers that hunt for a question or a
  check, or answers an AI assistant wrote for someone it plays.
- ``report``: many interviews, and what they found.

Nothing here is stored, sent to Kobo, or read from a survey's submissions.
"""
