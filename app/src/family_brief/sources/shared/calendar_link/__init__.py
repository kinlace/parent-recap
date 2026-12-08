"""The calendar links Source, all of its own Python in this folder (ADR 0051): how it is read
(`collector`), its part of the Household's config (`config`), its `setup calendar-link` step
(`setup`), what `doctor` checks of it (`doctor`), what uninstall tells the family (`uninstall`)
and its record in the registry of Sources (`record`). Shared code names this folder only where it
lists the Sources: the registry's list, the config's section and the list of setup commands. The
setup page's calendar links step stays theirs until that page is split by Source, and reaches this
folder through its record (`Source.code`)."""
