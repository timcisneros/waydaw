/* Exercise note handling without an ALSA device. */
#define main relay_main
#define snd_seq_event_output_direct mock_output_direct
#include "../compat/waydaw-midi/relay.c"
#undef snd_seq_event_output_direct
#undef main
#include <assert.h>

static bool drop_next;
static unsigned int delivered;
static snd_seq_event_t output[8];

int mock_output_direct(snd_seq_t *seq, snd_seq_event_t *event)
{
    (void)seq;
    if (drop_next) {
        drop_next = false;
        return -EAGAIN;
    }
    assert(delivered < sizeof(output) / sizeof(*output));
    output[delivered++] = *event;
    return 1;
}

static void send_note(struct controller *controller, snd_seq_event_type_t type, int velocity)
{
    snd_seq_event_t event;
    snd_seq_ev_clear(&event);
    snd_seq_ev_set_noteon(&event, 1, 61, velocity);
    event.type = type;
    relay_event(NULL, controller, &event);
}

static void expect_note(unsigned int index, snd_seq_event_type_t type, int velocity)
{
    assert(index < delivered);
    assert(output[index].type == type && output[index].data.note.velocity == velocity);
    assert(output[index].data.note.channel == 1 && output[index].data.note.note == 61);
}

int main(void)
{
    struct controller controller = { .name = "Fixture", .connected = true };

    // A failed physical release can recover on a later scan while connected.
    send_note(&controller, SND_SEQ_EVENT_NOTEON, 64);
    drop_next = true;
    send_note(&controller, SND_SEQ_EVENT_NOTEOFF, 23);
    release_notes(NULL, &controller);
    expect_note(1, SND_SEQ_EVENT_NOTEOFF, 23);
    release_notes(NULL, &controller);
    assert(delivered == 2);

    // A release generated on unplug survives another failure and a reconnect.
    delivered = 0;
    send_note(&controller, SND_SEQ_EVENT_NOTEON, 64);
    controller.connected = false;
    drop_next = true;
    release_notes(NULL, &controller);
    assert(delivered == 1);
    controller.connected = true;
    release_notes(NULL, &controller);
    expect_note(1, SND_SEQ_EVENT_NOTEOFF, 0);
    release_notes(NULL, &controller);
    assert(delivered == 2);

    // A repeat press must follow the earlier release and preserve its event type.
    delivered = 0;
    send_note(&controller, SND_SEQ_EVENT_NOTEON, 64);
    drop_next = true;
    send_note(&controller, SND_SEQ_EVENT_NOTEON, 0);
    drop_next = true;
    send_note(&controller, SND_SEQ_EVENT_NOTEON, 65);
    assert(delivered == 1);
    send_note(&controller, SND_SEQ_EVENT_NOTEON, 66);
    expect_note(1, SND_SEQ_EVENT_NOTEON, 0);
    expect_note(2, SND_SEQ_EVENT_NOTEON, 66);
    release_notes(NULL, &controller);
    assert(delivered == 3);
    send_note(&controller, SND_SEQ_EVENT_NOTEOFF, 0);

    // A dropped press never becomes a held note.
    delivered = 0;
    drop_next = true;
    send_note(&controller, SND_SEQ_EVENT_NOTEON, 64);
    controller.connected = false;
    release_notes(NULL, &controller);
    assert(delivered == 0);
    puts("MIDI relay note delivery and retry checks passed.");
    return 0;
}
