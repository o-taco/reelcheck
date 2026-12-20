"""TEXT method (Raymond's). Not built yet."""


def analyze_text(video):
    """Score a reel from a written script of it, using a text-only model.

    Args:
        video: path to the reel (str or Path).

    Pipeline:
        1. Whisper turns the speech into timestamped transcript lines.
        2. ffmpeg pulls keyframes and a vision model describes each one
           (cuts, zooms, on-screen captions).
        3. The audio track is described (music mood, swells, sound effects).
        4. Everything is merged, in time order, into one channel-tagged script.
        5. A text-only model scores the script. Build its prompt from
           rubric.rubric_text(), rubric.SCORING_RULES and rubric.OUTPUT_FORMAT,
           the same text the direct method uses, so the comparison is fair.
        6. rubric.validate_result(raw, duration) cleans the answer. If it comes
           back with valid=False, retry or raise: those zeros are not real scores.

    Example script:
        [00.0-03.2] [transcript] "They never tell you this about your water."
        [01.0] [visual] Fast punch-in zoom on the speaker's face, red caption "WARNING"
        [02.5] [audio] Low ominous drone starts, then a bass hit

    Returns a dict with the same keys as direct_mllm.analyze_direct:
        scores      {category id: 0-3}                           (from validate_result)
        evidence    [{category, start, end, channel, evidence}]  (from validate_result)
        summary     str                                          (from validate_result)
        warnings    [str]                                        (from validate_result)
        valid       True                                         (from validate_result)
        reel        file name without the extension
        method      "text"
        model       the scoring model
        config_id   short hash of everything that affects the output
        duration    reel length in seconds (video.probe_duration)
        seconds     how long the analysis took
        tokens      {"input", "output", "thinking", "total"}
        raw_output  the model's raw text (the API never sends this to users)
        script      the merged script, useful for debugging (also never sent)

    compare.py reads one JSON file per reel: results/text/<reel>.run1.json.
    Raise direct_mllm.ModelError when a model call fails; the API turns it into a 502.
    """
    raise NotImplementedError("The text method is not built yet.")
