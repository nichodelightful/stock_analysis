Drop primary sources for the deep Oracle analysis here (they are sent to the model as-is):
  *.pdf   press release, 10-Q, slide deck           (sent as PDF document blocks)
  *.txt / *.md / *.html   call transcript, filings text, articles (HTML is stripped to text)
Name files so the label is clear, e.g. 10-Q_FQ2FY27.pdf, press_release.pdf, call_transcript.txt, prior_quarter_FQ1.pdf
Optional: metrics.json with prior-quarter numbers, e.g. {"rpo_prev_q_bn": 455, "capex_prev_q_bn": 12.0}
Nothing here is uploaded anywhere except to the Anthropic API call you run yourself.
