/*
 * Clients that move money between accounts and note every confirmed transaction on a separate disk.
 *
 * Usage: ledger CLIENTS DEVICE. Client c writes the number of its last confirmed transaction to sector c.
 * Client 2 works like a logical replication worker: transaction n comes from position n of another server.
 * Client 3 prepares its transactions and commits each one when the next PREPARED are prepared too.
 */
#define _GNU_SOURCE
#include <fcntl.h>
#include <libpq-fe.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#define PREPARED 12

static void
execute(PGconn *conn, unsigned c, const char *sql, ExecStatusType expected)
{
	PGresult   *r = PQexec(conn, sql);

	if (PQresultStatus(r) != expected)
	{
		fprintf(stderr, "client %u: %s", c, PQerrorMessage(conn));
		exit(1);
	}
	PQclear(r);
}

static void
run(unsigned c, const char *device)
{
	unsigned   *note;
	int			fd = open(device, O_WRONLY | O_DIRECT);
	PGconn	   *conn = PQconnectdb("host=/tmp user=postgres dbname=postgres");

	if (fd < 0 || PQstatus(conn) != CONNECTION_OK || posix_memalign((void **) &note, 4096, 512))
		exit(1);
	memset(note, 0, 512);
	srandom(time(NULL) * 31 + c);
	if (c == 2)
		execute(conn, c, "SELECT pg_replication_origin_session_setup('o')", PGRES_TUPLES_OK);
	for (unsigned n = 1;; n++)
	{
		int			a = 1 + random() % 9000,
					b = a + 1 + random() % 1000,
					amount = 1 + random() % 1000;
		char		before[80] = "";
		char		after[60] = "COMMIT";
		char		sql[500];

		if (c == 2)
			snprintf(before, sizeof(before), "SELECT pg_replication_origin_xact_setup('0/%X', now());", n);
		if (c == 3)
		{
			/* nobody else uses these accounts, and prepared transactions keep their locks */
			a = 10001 + n % 32 * 2;
			b = a + 1;
			snprintf(after, sizeof(after), "PREPARE TRANSACTION '%u'", n);
		}
		snprintf(sql, sizeof(sql),
				 "BEGIN; %s UPDATE account SET balance = balance - %d WHERE id = %d;"
				 "UPDATE account SET balance = balance + %d WHERE id = %d;"
				 "INSERT INTO journal (client, n, a, b, amount) VALUES (%u, %u, %d, %d, %d); %s",
				 before, amount, a, amount, b, c, n, a, b, amount, after);
		execute(conn, c, sql, PGRES_COMMAND_OK);
		note[0] = c;
		note[1] = n;
		if (pwrite(fd, note, 512, c * 512) != 512)
			exit(1);
		if (c == 3 && n > PREPARED)
		{
			snprintf(sql, sizeof(sql), "COMMIT PREPARED '%u'", n - PREPARED);
			execute(conn, c, sql, PGRES_COMMAND_OK);
		}
	}
}

int
main(int argc, char **argv)
{
	for (unsigned c = 0; c < (unsigned) atoi(argv[1]); c++)
		if (fork() == 0)
			run(c, argv[2]);
	while (wait(NULL) > 0);
	return 0;
}
