<img src="docs/brand/parent-recap-mark.svg" width="72" height="72" alt="" />

# Parent Recap

<sub>Tekijä: Kinlace</sub>

[English](README.md) · **Suomi** · [简体中文](README.zh-CN.md)

**Verkkosivu ja käyttöönotto: [parentrecap.com](https://parentrecap.com/?lang=fi)** · Uutisissa: [Yle News 17.12.2026](https://yle.fi/a/74-20262731) (englanniksi)

Joka ilta yksi lyhyt sähköposti vanhemmille Suomessa ja Alankomaissa: Parent Recap kokoaa Wilman, koulun sähköpostin, luokan WhatsApp-ryhmien, MyClubin, eVakan, Eepoksen ja Social Schoolsin viestit siihen, mitä pitää tietää, mitä tehdä ja mihin mennessä, lapsittain ja jokaiselle vanhemmalle omalla kielellään.

[![Klo 21 yksi lyhyt sähköposti: Parent Recap -kooste puhelimessa](docs/images/demo.jpg)](https://parentrecap.com/?lang=fi#demo)

▶ [Katso minuutin esittelyvideo](https://parentrecap.com/?lang=fi#demo) (englanniksi) sivulla [parentrecap.com](https://parentrecap.com/?lang=fi)

Joka ilta Parent Recap lukee paikat, joista lastesi asiat tulevat, antaa oman Claudesi tai ChatGPT:si kirjoittaa lyhyen koosteen ja lähettää sen sähköpostilla sinulle ja kumppanillesi, kummallekin omalla kielellään:

- **Wilma**: koulun viestit, tiedotteet, tulevat kokeet, läksyt, opettajien tuntimerkinnät, kuten selvittämätön poissaolo, ja seuraavan koulupäivän lukujärjestys ja tavalliset koulutunnit, kun päivä alkaa tai päättyy eri aikaan kuin yleensä
- **WhatsApp**: valitsemasi vanhempien, joukkueiden ja harrastusten ryhmät, ja haluamistasi ryhmistä muutaman rivin yhteenveto muusta keskustelusta
- **MyClub**: seuran harjoitusten ja otteluiden kalenteri
- **Kalenterilinkit**: joukkueen tai seuran sovelluksen kalenteri, kuten Nimenhuuto, laget.se, Holdsport, SpielerPlus, TeamSnap tai Vklass, sovelluksen antamasta iCal-linkistä
- **Gmail**: valitsemiesi koulujen, opettajien ja seurojen sähköpostit

Kooste on ryhmitelty lapsittain, ja siinä ovat hoidettavat asiat määräaikoineen. Uudet tapahtumat tulevat kalenteriliitteenä, jonka lisäät kalenteriisi yhdellä napautuksella.

- Maksuton ja avointa lähdekoodia
- Toimii omalla Macillasi tai Windows-tietokoneellasi, Claude-tilauksellasi tai millä tahansa ChatGPT-tilauksella, ilmaisellakin
- Käyttöönotto vie noin 10 minuuttia, ja ensimmäinen kooste tulee jo käyttöönoton aikana

## Asennus

Avaa Macilla Pääte (paina ⌘-välilyönti, kirjoita Pääte ja paina Enter), liitä tämä rivi ja paina Enter:

```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/kinlace/parent-recap/stable/get.sh)"
```

Avaa Windows 11 -tietokoneella PowerShell (paina Windows-näppäintä, kirjoita PowerShell ja paina Enter) ja liitä sen sijaan tämä rivi:

```powershell
irm https://raw.githubusercontent.com/kinlace/parent-recap/stable/install.ps1 | iex
```

Selaimeen aukeaa asetussivu, joka opastaa loput suomeksi, englanniksi tai kiinaksi. Pidä Pääte- tai PowerShell-ikkuna auki, kunnes käyttöönotto on valmis.

Tietokoneen täytyy olla noin klo 21 päällä tai lepotilassa, ja sinun täytyy olla kirjautuneena. Eikö sinulla ole sellaista tietokonetta? Ylläpitäjät ajavat Parent Recapia muutamalle kutsutulle perheelle, ja silloin se lukee vain Wilmaa ja MyClubia.

Macilla ja Windows-tietokoneella Parent Recap päivittää itsensä: iltakoosteen jälkeen se lukee `stable`-haaran `release.json`-tiedoston ja asentaa uuden version, aikaisintaan vuorokauden kuluttua siitä, kun se ensimmäisen kerran huomasi version. Versiota, joka ei muuta mitään, mitä perheesi käyttää, esimerkiksi korjausta koulujärjestelmään, jota et ole yhdistänyt, ei asenneta. Päivitykset saa pois päältä Parent Recap Settingsin viimeisen vaiheen kytkimellä tai kirjoittamalla Päätteeseen tai PowerShelliin `parent-recap update off`; `parent-recap update on` kytkee ne takaisin päälle. Jos uusi versio osoittautuu huonoksi, `parent-recap switch-back` palauttaa käyttöön edellisen version. [Updating](docs/install.md#updating) (englanniksi) kertoo, miten se toimii, ja [SECURITY.md](SECURITY.md#how-parent-recap-updates-itself) (englanniksi), mitä se lataa ja miten jokainen lataus tarkistetaan.

Lisää ohjeessa [Installing Parent Recap](docs/install.md) (englanniksi): mitä tarvitset, ylläpidetty versio, muut asennustavat, päivittäminen ja poistaminen. [On Windows](docs/windows.md) (englanniksi) kertoo, mikä Windowsilla on toisin.

## Yksityisyys

- Parent Recap toimii omalla tietokoneellasi. Sen ainoa palvelin on ylläpitäjien yhdyskäytävä, joka lähettää koosteen osoitteesta `brief@parentrecap.com` eikä säilytä siitä kopiota. Jos koosteen kirjoittaa Claude tai ChatGPT ja olet yhdistänyt Gmailin, voit lähettää sen sen sijaan omasta Gmailistasi, jolloin palvelintamme ei käytetä lainkaan, ellet ota ajoraporttia käyttöön tai lähetä vikailmoitusta
- Jokaisen illan ajon jälkeen tietokoneesi lähettää yhdyskäytävälle ajoraportin (Run Report): miten ajo päättyi, kiintein sanoin ja numeroin (versio, ajon kesto, mitä kustakin lähteestä luettiin tai miksi se epäonnistui, lähtikö kooste, miten edellinen päivitys onnistui), ei koskaan viestejäsi, nimiä, osoitteita tai polkuja. Lähetetty on täsmälleen se, minkä ajo kirjoitti tiedostoon `~/.family/last-run.json`, ja yhdyskäytävä säilyttää sitä 30 päivää. Se on päällä, kun yhdyskäytävä lähettää koosteesi, ja asetussivun Valmis-vaiheen kytkin tai asetuksen `run_report.enabled: false` lisääminen asetustiedostoon ottaa sen pois. Kun lähetät omasta Gmailistasi, se on pois päältä, eikä palvelimellemme lähde mitään, ellet ota sitä käyttöön samasta kytkimestä tai asetuksella `run_report.enabled: true` tai lähetä vikailmoitusta; tietokoneesi on silti yhteydessä tekoälyysi, Gmailiin, lähteisiin ja muihin [SECURITY.md](SECURITY.md#delivering):n luettelemiin palvelimiin, kuten päivityksiä varten GitHubiin
- Salasanat, myös Wilman, pysyvät tietokoneesi omassa salasanasäilössä: Macilla avainnipussa, Windowsissa tunnistetietojen hallinnassa
- Gmailista luetaan vain valitsemiesi lähettäjien viestit, ja sen kautta lähetetään kooste vain, jos itse valitset niin; WhatsAppista säilytetään vain valitsemasi ryhmät
- Jokainen kooste ja viestit, joista se tehtiin, arkistoidaan tietokoneellesi kansioon `~/ParentRecap/`
- Macilla voit ottaa käyttöön avustajan välityksen (Agent Relay), jolloin pilvessä toimiva tekoälyavustaja, kuten ChatGPT tai Muse, voi kysyä asioita Macisi Parent Recapilta. Se on pois päältä, kunnes otat sen käyttöön. Avustajasi kysymykset ja Macisi vastaukset kulkevat ylläpitäjien yhdyskäytävän kautta päästä päähän salattuina, ja avain on vain Macillasi: yhdyskäytävä näkee vain, että avustaja otti yhteyden, milloin ja kuinka paljon dataa kulki, eikä se pysty lukemaan niitä eikä tallenna niistä mitään. Avustajasi lukee saman suodattimen läpi kuin Macillasi toimiva avustaja ([Mitä tekoäly näkee](#mitä-tekoäly-näkee)), ja minkä se lukee, menee sitä ylläpitävälle yritykselle. Kun poistat välityksen käytöstä, kaikki avustajat katkaistaan heti, ja kun poistat Parent Recapin, kaikki välityksen Macillesi tallentamat tiedostot poistetaan. Lisää: [SECURITY.md](SECURITY.md#the-agent-relay)

Mihin kaikki tiedot menevät ja missä kukin salasana on: [SECURITY.md](SECURITY.md) (englanniksi).

## Mitä tekoäly näkee

Oma Claudesi tai ChatGPT:si kirjoittaa koosteen. Ennen kuin mitään lähtee tietokoneeltasi:

- Muiden ihmisten nimet, puhelinnumerot, sähköpostiosoitteet ja linkit korvataan paikkamerkeillä, ja lapsesi näkyvät nimillä Kid A ja Kid B. Tietokoneesi palauttaa oikeat tiedot, joten koosteesi näyttää samalta
- Arkaluonteisilta näyttävät viestit, kuten diagnoosia, erityistä tukea, kiusaamista tai lastensuojelua koskevat, eivät mene tekoälylle lainkaan. Kooste kertoo, mistä ne voi lukea

Tämä vähentää sitä, mitä tekoäly saa, mutta ei takaa mitään: muu osa jokaisesta viestistä menee silti sille. Claude ja ChatGPT käsittelevät tiedot Yhdysvalloissa ja voivat oletuksena käyttää niitä mallien kouluttamiseen. Sen voi kytkeä pois Clauden kohdasta Settings > Privacy > "Help improve Claude" tai ChatGPT:n kohdasta Settings > Data controls > "Improve the model for everyone". Lisätietoja: [What the AI sees](docs/config.md#what-the-ai-sees) (englanniksi).

Jos käytät Claude Codea, Claude Desktopia tai Codexia, asennus lisää Parent Recapin niihin, joten voit kysyä agentiltasi esimerkiksi "mitä Mia tarvitsee huomenna?". Agentti lukee tietokoneellasi olevat viestit ja koosteet saman suodattimen läpi yhdellä erolla: lapsesi näkyvät omilla nimillään, koska agentin vastauksen ja sinun välissä ei ole mitään Parent Recapista. Muut ihmiset näkyvät englanniksi muodossa "classmate A" (luokkatoveri) tai "teacher C" (opettaja), ellet anna agenttisi nähdä heidän nimiään, puhelinnumerot, sähköpostiosoitteet ja linkit pysyvät paikkamerkkeinä, eivätkä arkaluonteiset viestit mene agentille. Se, mitä agenttisi lukee, menee sen tekoälyyhtiölle, Anthropicille tai OpenAI:lle, sen tilin ehdoilla, jolla agenttisi on kirjautunut. Tämä vähentää sitä, mitä yhtiö saa, mutta ei takaa mitään. `parent-recap doctor` kertoo, kuinka usein agenttisi on kysynyt.

## Usein kysyttyä

<a id="change-settings"></a>

### Miten muutan asetuksia myöhemmin?

Avaa Parent Recap Settings: Macilla etsi se Spotlightilla (Komento-välilyönti), Windowsissa löydät sen Käynnistä-valikosta. Asetussivu aukeaa, ja siellä voit muuttaa, kuka koosteen saa, mihin aikaan se tulee, WhatsApp-ryhmät ja lähteet. Asetuksesi säilyvät.

Tai liitä kohdan [Asennus](#asennus) rivi uudelleen: Macilla Päätteeseen, Windowsissa PowerShelliin. Tai kirjoita Claude Codessa `/parent-recap:manage` tai Codexissa `$parent-recap-manage`, tai kerro vain, mitä haluat muuttaa.

### Kannettavani oli illalla kiinni. Miksi kooste tuli vasta seuraavana aamuna?

Tietokone herää koostetta varten, mutta suljettu kannettava voi etenkin akulla mennä takaisin lepotilaan ennen kuin kooste on valmis. Silloin kooste valmistuu, kun seuraavan kerran avaat kannettavan, ja sen alussa kerrotaan siitä. Mitään ei jää pois: kooste kattaa silti sen illan. Jos haluat koosteen ajallaan joka ilta ilman, että tietokone on päällä, kysy ylläpitäjiltä ylläpidetystä versiosta (katso [Asennus](#asennus)).

### Tietokone ei ollut päällä koosteen aikaan. Milloin kooste tulee?

Jos tietokone oli koosteen aikaan sammutettu, lepotilassa tai kukaan ei ollut kirjautuneena, väliin jäänyt kooste lähetetään, kun tietokone on taas päällä, kunhan koosteen ajasta on alle 10 tuntia (klo 21:n koosteelle seuraavaan aamuun klo 7:ään asti). Sen alussa kerrotaan, että se lähetettiin myöhässä, ja siinä on kaikki edellisen koosteen jälkeen tullut. Myöhemmin sitä ei enää lähetetä: seuraavan illan kooste kattaa myös väliin jääneen illan, joten et saa kahta koostetta tunnin välein. Itse käynnistämäsi kooste tehdään aina.

### Voinko nähdä oikean koosteen ennen kuin yhdistän mitään?

Voit. Kun Parent Recap on asennettu, kirjoita Terminaaliin tai PowerShelliin `parent-recap demo --to sinä@example.com --language fi` (`en` tai `zh` englanniksi tai kiinaksi), tai pyydä esittelykoostetta asennuskeskustelussa. Parent Recap tekee silloin kerran koosteen keksityn perheen viikon viesteistä ja lähettää sen sinulle sähköpostilla. Koosteen alussa kerrotaan, että se on esittely. Mitään lähdettä ei lueta, eivätkä asetuksesi, tilasi tai arkistosi muutu: tietokoneelta lähtee vain kutsu tekoälylle, jota tietokoneesi jo käyttää, ja koosteen lähetys. Kooste lähetetään osoitteesta `brief@parentrecap.com` ylläpitäjien palvelimen kautta. Ellei tietokoneellasi jo ole Gateway Keytä, jolla siihen osoitteeseen saa lähettää, osoitteeseen tulee ensin sähköposti, jossa on vahvistuslinkki, kuten jokaiselle vastaanottajalle. Paina sitä 15 minuutin kuluessa, niin esittelykooste tulee perässä. Jos osoitetta ei vahvisteta, kooste tallennetaan tietokoneellesi sivuksi, jonka voit avata. Tarkemmin [SECURITY.md](SECURITY.md#the-demo-brief):ssä (englanniksi).

## Kiitokset

Parent Recap lukee Wilmaa Antti Karjalaisen [wilma CLI:n](https://github.com/aikarjal/wilmai) (WilmAI) avulla. Se on ilmaista ja avointa lähdekoodia MIT-lisenssillä. Ilman sitä koosteessa ei olisi Wilmaa.

## Vastuuvapauslauseke

Avoimen lähdekoodin työkalu, jonka vanhemmat ovat tehneet omaan käyttöönsä. Sillä ei ole yhteyttä Vismaan (Wilma), Eepokseen, myClubiin, Metaan (WhatsApp) tai Googleen, eivätkä ne ole hyväksyneet sitä. Wilmaa luetaan epävirallisella, yhteisön ylläpitämällä [wilma CLI:llä](https://github.com/aikarjal/wilmai). Jos jokin lähde lakkaa toimimasta, ota yhteyttä Parent Recapin tai wilma CLI:n ylläpitäjiin, älä näihin yrityksiin.

Osallistumisesta kertoo [CONTRIBUTING.md](CONTRIBUTING.md) (englanniksi). Tietoturvaongelman voi ilmoittaa luottamuksellisesti [SECURITY.md](SECURITY.md#reporting-a-security-problem):n ohjeen mukaan (englanniksi). Lisenssi: [MIT](LICENSE).
